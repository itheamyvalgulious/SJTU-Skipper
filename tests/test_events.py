from __future__ import annotations

import threading

import pytest

from core.context import get_current_user_id, require_user_id, user_context
from core.events import CLOCK_TICK, EVENT_ERROR, Clock, EventBus


def test_on_emit_and_flush() -> None:
    bus = EventBus()
    seen: list[dict] = []
    bus.on("demo", lambda e: seen.append(dict(e.payload)))
    bus.start()
    try:
        bus.emit("demo", value=1)
        assert bus.flush(2.0)
        assert seen == [{"value": 1}]
    finally:
        bus.stop()


def test_flush_drains_prestart_events() -> None:
    bus = EventBus()
    seen: list[int] = []
    bus.on("demo", lambda e: seen.append(e.get("value")))
    bus.emit("demo", value=7)
    assert bus.flush(2.0)
    assert seen == [7]


def test_once_and_off() -> None:
    bus = EventBus()
    bus.start()
    seen: list[int] = []
    sub = bus.on("demo", lambda e: seen.append(1))
    bus.once("demo", lambda e: seen.append(2))
    try:
        bus.emit("demo")
        bus.emit("demo")
        assert bus.flush(2.0)
        assert seen == [1, 2, 1]
        sub.cancel()
        bus.emit("demo")
        assert bus.flush(2.0)
        assert seen == [1, 2, 1]
    finally:
        bus.stop()


def test_wildcard_and_priority() -> None:
    bus = EventBus()
    order: list[str] = []
    bus.on("*", lambda e: order.append("wild"), priority=0)
    bus.on("demo", lambda e: order.append("low"), priority=-1)
    bus.on("demo", lambda e: order.append("high"), priority=10)
    bus.start()
    try:
        bus.emit("demo")
        assert bus.flush(2.0)
        assert order == ["high", "wild", "low"]
    finally:
        bus.stop()


def test_handler_exception_emits_error_event() -> None:
    bus = EventBus()
    errors: list[dict] = []
    bus.on("boom", lambda e: (_ for _ in ()).throw(RuntimeError("x")))
    bus.on(EVENT_ERROR, lambda e: errors.append(dict(e.payload)))
    bus.start()
    try:
        bus.emit("boom")
        assert bus.flush(2.0)
        assert errors and errors[0]["source_event"] == "boom"
    finally:
        bus.stop()


def test_named_and_typed_events_interop() -> None:
    bus = EventBus()
    event_type = bus.define("custom.event")
    received = []
    bus.on(event_type, lambda event: received.append(("typed", event.get("value"))))
    bus.on("custom.event", lambda event: received.append(("named", event.get("value"))))
    bus.emit("custom.event", value=1)
    bus.emit(event_type, value=2)
    assert bus.flush(2.0)
    assert received == [("typed", 1), ("named", 1), ("typed", 2), ("named", 2)]


def test_clock_tick() -> None:
    bus = EventBus()
    ticks: list[int] = []
    received = threading.Event()

    def on_tick(event):
        ticks.append(event.get("tick"))
        if len(ticks) >= 2:
            received.set()

    bus.on(CLOCK_TICK, on_tick)
    bus.start()
    clock = Clock(bus, interval=0.05)
    clock.start()
    try:
        assert received.wait(2.0)
        assert ticks[:2] == [1, 2]
    finally:
        clock.stop()
        clock.join(2.0)
        bus.stop()


def test_flush_timeout_when_handler_slow() -> None:
    bus = EventBus()
    started = threading.Event()
    release = threading.Event()

    def slow(event) -> None:
        started.set()
        release.wait()

    bus.on("slow", slow)
    bus.start()
    try:
        bus.emit("slow")
        assert started.wait(1.0)
        assert not bus.flush(timeout=0.01)
        release.set()
        assert bus.flush(2.0)
    finally:
        release.set()
        bus.stop()


def test_dispatch_restores_owner_and_clears_global_context() -> None:
    bus = EventBus()
    seen = []
    bus.on("*", lambda event: seen.append(get_current_user_id()))
    with user_context("u-alice"):
        bus.emit("personal")
        bus.emit(CLOCK_TICK)
        with user_context(None):
            with pytest.raises(PermissionError):
                require_user_id()
            bus.emit("global")
    with user_context("u-bob"):
        assert bus.flush()
        assert require_user_id() == "u-bob"
    assert seen == ["u-alice", None, None]
