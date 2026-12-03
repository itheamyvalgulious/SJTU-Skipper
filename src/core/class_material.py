from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path

from core.streams import StreamKind
from core.coverage import CoverageStore
from core.media import MediaKind

logger = logging.getLogger(__name__)


def read_log(path: Path) -> list[dict]:
    """Read an append-only JSONL log. Ignore an incomplete last line."""

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    records: list[dict] = []
    lines = raw.splitlines()
    complete = raw.endswith("\n")
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            if index == len(lines) - 1 and not complete:
                logger.debug("ignoring partial trailing line in %s", path)
            else:
                logger.warning("ignoring malformed line %d in %s", index + 1, path)
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def collect_material(ctx, session_id: str) -> list[dict]:
    result = []
    session = ctx.streams.get_session(session_id)
    video_coverage = None
    for stream, filename in (
        (StreamKind.TRANSCRIPT, "transcript.jsonl"),
        (StreamKind.VISUAL, "visual.jsonl"),
    ):
        records = read_log(ctx.data_dir / "sessions" / session_id / filename)
        if session is not None:

            def identity(record):
                return (
                    round(float(record["start"]), 3)
                    if record.get("start") is not None
                    else None,
                    round(float(record["end"]), 3)
                    if record.get("end") is not None
                    else None,
                    record.get("text"),
                )

            known = Counter(identity(record) for record in records)
            for item in getattr(session, stream).items_since(0):
                record = {"text": item.text, "start": item.start, "end": item.end}
                key = identity(record)
                if known[key]:
                    known[key] -= 1
                else:
                    records.append(record)
        for record in records:
            if stream == StreamKind.VISUAL and record.get("error"):
                if video_coverage is None:
                    video_coverage = CoverageStore(ctx.data_dir, session_id)
                if video_coverage.covers(
                    MediaKind.VIDEO, record["start"], record["end"]
                ):
                    continue
                error = record["error"]
                record = {
                    **record,
                    "text": (
                        f"该时间段未取得板书：{error['message']} "
                        f"({error['code']}, attempts={error['attempts']})"
                    ),
                }
            if str(record.get("text", "")).strip():
                result.append({**record, "stream": stream, "origin": session_id})
    result.sort(
        key=lambda record: (
            float(record.get("start") or 0),
            record["stream"],
            record.get("index", 0),
        ),
    )
    return result


def render(records: list[dict]) -> str:
    entries = []
    for record in records:
        start = record.get("start")
        stamp = "manual" if start is None else f"{float(start):.3f}s"
        label = (
            ("板书识别缺口" if record.get("error") else "板书增量")
            if record["stream"] == StreamKind.VISUAL
            else "讲授"
        )
        if record.get("error") and record.get("end") is not None:
            stamp += f"-{float(record['end']):.3f}s"
        entries.append(f"[{stamp}] {label}\n{record['text']}")
    return "\n\n".join(entries) + ("\n" if entries else "")
