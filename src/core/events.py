"""Append-only stream event bus and wall-clock ticks.

The bus dispatches events on one dedicated thread, preserving order.  Producers
(ffmpeg readers, workers, HTTP requests) only enqueue and never block on
handlers.  Active ``user_id`` context is captured on ``emit`` and restored around
each handler on the dispatcher thread.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .context import get_current_user_id, user_context, validate_user_id

logger = logging.getLogger("lecture_agent.events")

CLOCK_TICK = "clock.tick"
EVENT_ERROR = "event.error"


@dataclass(frozen=True, slots=True)
class EventType:
    name: str
    description: str = ""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    payload: Mapping[str, Any]
    ts: float
    event_id: int

    def get(self, key: str, default: Any = None) -> Any:
        return self.payload.get(key, default)


Handler = Callable[[Event], None]


@dataclass(slots=True)
class Subscription:
    bus: EventBus
    type: str
    handler: Handler
    plugin_id: str = ""
    priority: int = 0
    once: bool = False
    seq: int = 0
    active: bool = True

    def cancel(self) -> None:
        self.bus.off(self)


class EventBus:
    """Thread-safe, ordered event dispatcher."""

    def __init__(self, *, name: str = "events") -> None:
        self.name = name
        self._types: dict[str, EventType] = {}
        self._handlers: dict[str, list[Subscription]] = {}
        self._any: list[Subscription] = []
        self._lock = threading.RLock()
        self._queue: deque[Event] = deque()
        self._thread: threading.Thread | None = None
        self._running = False
        self._pending = 0
        self._pending_cv = threading.Condition(self._lock)
        self._seq = 0
        self._event_id = 0
        self._logger = logger

    def define(self, name: str, description: str = "") -> EventType:
        if not name or not isinstance(name, str):
            raise ValueError("event type name must be a non-empty string")
        with self._lock:
            existing = self._types.get(name)
            if existing is not None:
                return existing
            event_type = EventType(name=name, description=description)
            self._types[name] = event_type
            return event_type

    def on(
        self,
        event_type: str | EventType,
        handler: Handler,
        *,
        plugin_id: str = "",
        priority: int = 0,
        once: bool = False,
    ) -> Subscription:
        if not callable(handler):
            raise TypeError("handler must be callable")
        name = str(event_type)
        with self._lock:
            self.define(name)
            self._seq += 1
            sub = Subscription(
                bus=self,
                type=name,
                handler=handler,
                plugin_id=plugin_id,
                priority=priority,
                once=once,
                seq=self._seq,
            )
            handlers = self._any if name == "*" else self._handlers.setdefault(name, [])
            handlers.append(sub)
            handlers.sort(key=lambda s: (-s.priority, s.seq))
            return sub

    def once(
        self, event_type: str | EventType, handler: Handler, **kwargs: Any
    ) -> Subscription:
        kwargs["once"] = True
        return self.on(event_type, handler, **kwargs)

    def off(self, subscription: Subscription | None) -> None:
        if subscription is None:
            return
        with self._lock:
            subscription.active = False
            self._purge_locked(lambda sub: sub is subscription)

    def remove_plugin(self, plugin_id: str) -> None:
        """Cancel and physically drop every subscription owned by a plugin."""

        with self._lock:
            self._purge_locked(lambda sub: sub.plugin_id == plugin_id)

    def _purge_locked(self, predicate: Callable[[Subscription], bool]) -> None:
        """Remove matching subscriptions from the dispatch lists.

        Deactivating alone leaked a reference (and the closure it captured) for
        the lifetime of the bus, which matters because plugins are unloaded and
        hot-reloaded at runtime.
        """

        def keep(sub: Subscription) -> bool:
            if predicate(sub):
                sub.active = False
                return False
            return True

        for name in list(self._handlers):
            kept = [sub for sub in self._handlers[name] if keep(sub)]
            if kept:
                self._handlers[name] = kept
            else:
                del self._handlers[name]
        self._any[:] = [sub for sub in self._any if keep(sub)]

    def handler_count(self, event_type: str | None = None) -> int:
        with self._lock:
            if event_type is None:
                return sum(
                    1 for subs in self._handlers.values() for sub in subs if sub.active
                ) + sum(1 for sub in self._any if sub.active)
            return sum(
                1 for sub in self._handlers.get(str(event_type), ()) if sub.active
            ) + sum(1 for sub in self._any if sub.active)

    def emit(self, event_type: str | EventType, **payload: Any) -> Event:
        name = str(event_type)
        if name not in (CLOCK_TICK, EVENT_ERROR) and "user_id" not in payload:
            uid = get_current_user_id()
            if uid is not None:
                payload["user_id"] = uid
        with self._lock:
            self._event_id += 1
            event = Event(
                type=name,
                payload=MappingProxyType(payload),
                ts=time.time(),
                event_id=self._event_id,
            )
            self._pending += 1
            self._queue.append(event)
            self._pending_cv.notify_all()
            return event

    def flush(self, timeout: float | None = 10.0) -> bool:
        """Wait until every emitted event has been dispatched."""

        deadline = None if timeout is None else time.monotonic() + timeout
        with self._pending_cv:
            while self._pending:
                if self._thread is threading.current_thread():
                    return False
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._ensure_dispatcher_locked()
                self._pending_cv.wait(remaining)
            return True

    def _ensure_dispatcher_locked(self) -> None:
        # A pre-start flush and a timed-out stop must not create a second reader.
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._dispatch_loop, name=f"{self.name}-dispatcher", daemon=True
            )
            self._thread.start()

    def start(self) -> None:
        with self._lock:
            self._running = True
            self._ensure_dispatcher_locked()
            self._pending_cv.notify_all()

    def stop(self, timeout: float = 5.0) -> None:
        with self._pending_cv:
            self._running = False
            self._pending_cv.notify_all()
            thread = self._thread
            if thread is None or thread is threading.current_thread():
                return
            self._pending_cv.wait_for(
                lambda: self._thread is not thread or self._running,
                timeout,
            )

    @property
    def running(self) -> bool:
        return self._running

    def _dispatch_loop(self) -> None:
        while True:
            with self._pending_cv:
                while not self._queue:
                    if not self._running:
                        self._thread = None
                        self._pending_cv.notify_all()
                        return
                    self._pending_cv.wait()
                event = self._queue.popleft()
            self._dispatch(event)

    def _dispatch(self, event: Event) -> None:
        uid = event.payload.get("user_id")
        try:
            if uid is not None:
                try:
                    uid = validate_user_id(uid)
                except ValueError:
                    self._logger.error("Invalid event owner: type=%s", event.type)
                    return
            with self._lock:
                merged = [*self._handlers.get(event.type, ()), *self._any]
            merged.sort(key=lambda s: (-s.priority, s.seq))
            with user_context(uid):
                for sub in merged:
                    if not sub.active:
                        continue
                    if sub.once:
                        sub.active = False
                        with self._lock:
                            self._purge_locked(lambda item, _sub=sub: item is _sub)
                    try:
                        sub.handler(event)
                    except Exception:
                        self._logger.exception(
                            "event handler failed: type=%s plugin=%s",
                            event.type,
                            sub.plugin_id or "<anonymous>",
                        )
                        if event.type != EVENT_ERROR:
                            self.emit(
                                EVENT_ERROR,
                                source_event=event.type,
                                plugin_id=sub.plugin_id,
                                error="handler failed",
                                event_id=event.event_id,
                            )
        finally:
            with self._pending_cv:
                self._pending -= 1
                self._pending_cv.notify_all()


class Clock(threading.Thread):
    """Emit ``clock.tick`` every ``interval`` seconds."""

    def __init__(
        self,
        bus: EventBus,
        interval: float = 1.0,
        *,
        name: str = "clock",
        autostart: bool = False,
    ) -> None:
        super().__init__(name=name, daemon=True)
        self.bus = bus
        self.interval = max(0.05, float(interval))
        self._stop_event = threading.Event()
        self._tick = 0
        self.bus.define(CLOCK_TICK, "wall-clock tick")
        if autostart:
            self.start()

    def run(self) -> None:  # pragma: no cover - timing loop
        while not self._stop_event.wait(self.interval):
            self.tick_once()

    def tick_once(self) -> None:
        self._tick += 1
        self.bus.emit(
            CLOCK_TICK,
            ts=time.time(),
            tick=self._tick,
            interval=self.interval,
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2.0)
