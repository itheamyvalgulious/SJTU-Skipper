from __future__ import annotations

import threading
from collections import deque
from typing import Any


class _EOFType:
    pass


EOF = _EOFType()


class BoundedChannel[T]:
    def __init__(self, maxsize: int = 32) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be positive")
        self._maxsize = maxsize
        self._items: deque[T] = deque()
        self._condition = threading.Condition()
        self._closed = False

    def put(self, item: T, cancel_event: threading.Event | None = None) -> bool:
        with self._condition:
            while len(self._items) >= self._maxsize and not self._closed:
                if cancel_event is not None and cancel_event.is_set():
                    return False
                self._condition.wait(0.1)
            if self._closed or (cancel_event is not None and cancel_event.is_set()):
                return False
            self._items.append(item)
            self._condition.notify_all()
            return True

    def get(self, cancel_event: threading.Event | None = None) -> T | _EOFType:
        with self._condition:
            while not self._items and not self._closed:
                if cancel_event is not None and cancel_event.is_set():
                    return EOF
                self._condition.wait(0.1)
            if not self._items:
                return EOF
            item = self._items.popleft()
            self._condition.notify_all()
            return item

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()


class GroupChannel:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._channels: dict[str, BoundedChannel[Any]] = {}
        self._closed = False

    def channel(self, name: str, maxsize: int = 32) -> BoundedChannel[Any]:
        with self._lock:
            if name not in self._channels:
                self._channels[name] = BoundedChannel(maxsize)
                if self._closed:
                    self._channels[name].close()
            return self._channels[name]

    def close_all(self) -> None:
        with self._lock:
            self._closed = True
            channels = tuple(self._channels.values())
        for channel in channels:
            channel.close()
