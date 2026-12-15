"""Stable identities for scheduled lectures and manual media sources."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

_COURSE_TZ = ZoneInfo("Asia/Shanghai")


def lecture_id(course_id: str, begin: str | datetime) -> str:
    """Identify a lecture by its course and first scheduled period."""
    if isinstance(begin, str):
        text = begin.strip()
        normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
        begin = datetime.fromisoformat(normalized)
    if isinstance(begin, datetime) and begin.tzinfo is not None:
        # Aware instants take their Shanghai wall-clock parts; naive values
        # are already portal wall-clock times and pass through unchanged.
        begin = begin.astimezone(_COURSE_TZ)
    return f"{course_id}-{begin:%Y%m%d}-{begin:%H%M}"


def source_id(url: str) -> str:
    """Identify a manual source by its exact URL."""
    return "source-" + sha256(url.encode("utf-8")).hexdigest()[:20]
