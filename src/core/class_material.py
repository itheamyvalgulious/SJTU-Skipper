from __future__ import annotations

import json
import logging
from pathlib import Path

from core.scheduler import PhaseWorkspace

logger = logging.getLogger(__name__)


def recognition_feed(ctx, class_id: str, stream: str) -> dict:
    """Only expose committed windows from this run until the recording merges."""
    workspace = PhaseWorkspace(ctx.data_dir, class_id, "prepare")
    summary = workspace.resolve("transcript.jsonl" if stream == "stt" else "visual.jsonl")
    phase = next(
        (
            p for p in ctx.scheduler.snapshot().phases
            if p.class_id == class_id and p.phase == "prepare"
        ),
        None,
    )
    if (
        phase is not None
        and phase.state != "completed"
        and phase.meta.get("mode") != "live"
        and not any(g.id == "merge" and g.state == "completed" for g in phase.groups)
    ):
        files = [
            workspace.resolve(f"{stream}/{step.id}.jsonl")
            for group in phase.groups
            for step in group.steps
            if step.id.startswith(f"{stream}_") and step.state == "completed" and not step.error
        ]
    elif summary.is_file():
        files = [summary]
    else:
        files = [
            workspace.resolve(name)
            for name in workspace.list_files()
            if name.startswith(f"{stream}/") and name.endswith(".jsonl")
        ]
    records = [row for path in files for row in read_log(path)]
    records.sort(key=lambda row: float(row.get("start") or 0))
    return {"class_id": class_id, "entries": records, "items": records}


def read_log(path: Path) -> list[dict]:
    """Read an append-only JSONL log. Ignore an incomplete last line."""

    try:
        raw = path.read_bytes()
    except OSError:
        return []
    records: list[dict] = []
    lines = raw.splitlines()
    complete = raw.endswith(b"\n")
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
    workspace = PhaseWorkspace(ctx.data_dir, session_id, "prepare")
    result = []
    for stream, filename in (
        ("transcript", "transcript.jsonl"),
        ("visual", "visual.jsonl"),
    ):
        for record in read_log(workspace.resolve(filename)):
            if record.get("error") and not record.get("text"):
                error = record["error"]
                message = (
                    error.get("message", str(error))
                    if isinstance(error, dict)
                    else str(error)
                )
                record = {**record, "text": message}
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


def _video_times(start: float, end: float | None, parts):
    for number, part in enumerate(parts, 1):
        left, right = part["start"], part["end"]
        if end is None:
            if left <= start < right:
                yield f"视频 {number}：{round((start - left) * 1000)} ms"
                return
        elif start < right and left < end:
            first = round((max(start, left) - left) * 1000)
            last = round((min(end, right) - left) * 1000)
            yield f"视频 {number}：[{first}, {last}) ms"


def render(records: list[dict], *, parts=()) -> str:
    entries = []
    for record in records:
        start = record.get("start")
        stamp = "manual" if start is None else f"{float(start):.3f}s"
        label = (
            ("板书识别缺口" if record.get("error") else "板书增量")
            if record["stream"] == "visual"
            else "讲授"
        )
        if record.get("error") and record.get("end") is not None:
            stamp += f"-{float(record['end']):.3f}s"
        timing = f"[{stamp}]"
        if parts and record["stream"] == "visual" and start is not None:
            end = record.get("end")
            times = _video_times(
                float(start), None if end is None else float(end), parts
            )
            timing += "".join(f" [{time}]" for time in times)
        entries.append(f"{timing} {label}\n{record['text']}")
    return "\n\n".join(entries) + ("\n" if entries else "")
