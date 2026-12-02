from __future__ import annotations

import hashlib
import json

from core.streams import StreamKind


def digest(records: list[dict]) -> str:
    return hashlib.sha256(
        json.dumps(records, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def chunk_material(records: list[dict], start: float, end: float, overlap: float):
    core = [
        record
        for record in records
        if record.get("start") is not None and start <= float(record["start"]) < end
    ]
    context = [
        record
        for record in records
        if record.get("start") is not None
        and float(record["start"]) < start
        and float(record.get("end") or record["start"]) >= max(0, start - overlap)
    ]
    previous_visual = [
        record
        for record in records
        if record["stream"] == StreamKind.VISUAL
        and record.get("start") is not None
        and float(record["start"]) < start
    ][-3:]
    for record in previous_visual:
        if record not in context:
            context.append(record)
    return core, context
