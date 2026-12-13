"""Classify the same prepare records that the note source renders."""

import json
from pathlib import Path

from core.class_material import read_log


def material_text(record: dict) -> str:
    text = record.get("text")
    error = record.get("error")
    if error and not text:
        text = error.get("message", str(error)) if isinstance(error, dict) else error
    return str(text or "")


def has_material(records: list[dict]) -> bool:
    return any(material_text(row).strip() for row in records)


def visual_only_state(prepare: Path) -> tuple[bool, str]:
    """Use the current logs for mode and the recording status for the STT reason."""
    transcript = prepare / "transcript.jsonl"
    visual = prepare / "visual.jsonl"
    if has_material(read_log(transcript)):
        return False, ""
    has_visual = has_material(read_log(visual))
    if not has_visual and (visual.is_file() or transcript.is_file()):
        return False, ""

    try:
        status = json.loads((prepare / "stream_status.json").read_text("utf-8"))
    except (OSError, ValueError):
        status = None
    if isinstance(status, dict):
        if status.get("visual_only") is True:
            return True, str(status.get("reason") or "stt_unavailable")
        if has_visual and status.get("reason"):
            return True, str(status["reason"])
    return (True, "no_transcript") if has_visual else (False, "")
