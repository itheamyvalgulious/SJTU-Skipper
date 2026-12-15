from pathlib import Path


def resolve_preview(
    cues: list[dict], video_number: int, timestamp_ms: int
) -> tuple[Path, int, int]:
    """Return the section file, the time in that file and its start on the scene timeline."""
    if video_number != 1:
        raise ValueError("当前镜头只有一段预览．视频编号必须为 1．")
    for cue in cues:
        start_ms = round(cue["start"] * 1000)
        end_ms = round(cue["end"] * 1000)
        if start_ms <= timestamp_ms < end_ms:
            return cue["path"], timestamp_ms - start_ms, start_ms
    raise ValueError("指定时间不在当前镜头的预览范围内．")
