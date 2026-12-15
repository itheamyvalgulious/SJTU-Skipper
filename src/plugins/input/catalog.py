"""Catalog abstraction: resolve courses → recordings → stream URLs.

Wraps ``SJTUCatalog`` with per-account caching.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from integrations.sjtu_canvas import InputError, SJTUCatalog

_log = logging.getLogger("lecture_agent.plugins.input.catalog")
T = TypeVar("T")


class CatalogOperation(StrEnum):
    COURSES = "courses"
    COURSE_FILES = "course_files"
    RECORDINGS = "recordings"
    RECORDING_URL = "recording_url"
    RECORDING_STREAMS = "recording_streams"
    LIVES = "lives"
    LIVE_DEVICES = "live_devices"


class Catalog:
    """Lazy catalog that resolves token/base-url per user."""

    def __init__(self, credentials: Callable[[], tuple[str, str] | None]) -> None:
        self._credentials = credentials
        self._sjt_cat: SJTUCatalog | None = None
        self._cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self._lock = threading.RLock()
        self._users: dict[SJTUCatalog, int] = {}
        self._retired: set[SJTUCatalog] = set()
        self._closed = False

    def _with_catalog(self, loader: Callable[[SJTUCatalog], T]) -> tuple[SJTUCatalog, T]:
        with self._lock:
            if self._closed:
                raise InputError("The catalog is closed.")
            if self._sjt_cat is None:
                credentials = self._credentials()
                if not credentials:
                    raise InputError("未配置 Canvas 访问令牌．")
                base_url, token = credentials
                self._sjt_cat = SJTUCatalog(token=token, base_url=base_url)
            cat = self._sjt_cat
            self._users[cat] = self._users.get(cat, 0) + 1
        try:
            value = loader(cat)
            return cat, value
        finally:
            with self._lock:
                remaining = self._users[cat] - 1
                if remaining:
                    self._users[cat] = remaining
                else:
                    del self._users[cat]
                close = not remaining and cat in self._retired
                if close:
                    self._retired.remove(cat)
            if close:
                cat.close()

    def _cached(
        self, key: tuple[Any, ...], ttl: float, loader: Callable[[SJTUCatalog], T]
    ) -> T:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None and now - hit[0] < ttl:
                return hit[1]
        cat, value = self._with_catalog(loader)
        with self._lock:
            if self._sjt_cat is cat:
                self._cache[key] = (time.monotonic(), value)
        return value

    def has_token(self) -> bool:
        return self._credentials() is not None

    def list_courses(self) -> list[dict[str, Any]]:
        return self._cached(
            (CatalogOperation.COURSES,), 60.0, lambda cat: cat.list_courses()
        )

    def list_course_files(self, course_id: str) -> list[dict[str, Any]]:
        return self._cached(
            (CatalogOperation.COURSE_FILES, str(course_id)),
            60.0,
            lambda cat: cat.list_course_files(course_id),
        )

    def download_course_files(
        self,
        course_id: str,
        output_dir: Path | str,
        *,
        force: bool = False,
        file_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        _cat, result = self._with_catalog(
            lambda cat: cat.download_course_files(
                course_id, output_dir, force=force, file_ids=file_ids
            )
        )
        return result

    def list_recordings(self, course_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return self._cached(
            (CatalogOperation.RECORDINGS, str(course_id), int(limit)),
            30.0,
            lambda cat: cat.list_recordings(course_id, limit=limit),
        )

    def get_recording_url(self, course_id: str, video_id: str) -> str:
        return self._cached(
            (CatalogOperation.RECORDING_URL, str(course_id), str(video_id)),
            60.0,
            lambda cat: cat.get_recording_url(course_id, video_id),
        )

    def get_recording_streams(self, course_id: str, video_id: str) -> dict[str, str]:
        return self._cached(
            (CatalogOperation.RECORDING_STREAMS, str(course_id), str(video_id)),
            60.0,
            lambda cat: cat.get_recording_streams(course_id, video_id),
        )

    def list_lives(self, start: str, end: str) -> list[dict[str, Any]]:
        return self._cached(
            (CatalogOperation.LIVES, start, end),
            15.0,
            lambda cat: cat.list_lives(start, end),
        )

    def get_live_devices(self, live_id: str) -> list[dict[str, Any]]:
        return self._cached(
            (CatalogOperation.LIVE_DEVICES, str(live_id)),
            30.0,
            lambda cat: cat.get_live_devices(live_id),
        )

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self.reset()

    def reset(self) -> None:
        with self._lock:
            cat, self._sjt_cat = self._sjt_cat, None
            self._cache.clear()
            if cat is not None and self._users.get(cat, 0):
                self._retired.add(cat)
                cat = None
        if cat is not None:
            cat.close()
