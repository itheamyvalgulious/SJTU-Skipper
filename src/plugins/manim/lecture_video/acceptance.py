"""Check the final media before publication. Only target duration is advisory."""

import re
from pathlib import Path

from core.scheduler import StepContext

from .compose import _run, probe
from .storage import read

_TIME = r"([0-9]{2,}):([0-5][0-9]):([0-5][0-9])\.([0-9]{3})"
_INTERVAL = re.compile(rf"{_TIME} --> {_TIME}")


def _milliseconds(hours, minutes, seconds, ms):
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + ms


def _check_subtitles(path: Path, seconds: float) -> None:
    try:
        text = read(path)
    except OSError as exc:
        raise ValueError("Cannot read WebVTT subtitles") from exc
    header, *blocks = text.rstrip("\n").split("\n\n")
    if header != "WEBVTT" or not blocks:
        raise ValueError("Missing WebVTT header or cues")
    end = 0
    for block in blocks:
        timing, _, payload = block.partition("\n")
        match = _INTERVAL.fullmatch(timing)
        if not match or not payload.strip() or "-->" in payload:
            raise ValueError("Invalid WebVTT cue")
        fields = tuple(map(int, match.groups()))
        start, finish = _milliseconds(*fields[:4]), _milliseconds(*fields[4:])
        if start != end or finish <= start:
            raise ValueError("Subtitle overlap, gap or invalid interval")
        end = finish
    if abs(end / 1000 - seconds) > 0.25:
        raise ValueError("Subtitle end differs from measured video duration")


def check_video(directory: Path, *, ctx: StepContext) -> list[str]:
    video = directory.resolve() / "video.mp4"
    seconds, width, height, _, _ = probe(video, ctx=ctx)
    if abs(width / height - 16 / 9) > 0.005:
        raise ValueError("Expected a 16:9 video")
    _check_subtitles(directory / "subtitles.vtt", seconds)
    decode = _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-abort_on",
            "empty_output",
            "-f",
            "mov",
            "-i",
            str(video),
            "-map",
            "0:v:0",
            "-f",
            "null",
            "-",
        ],
        ctx,
        300,
    )
    if decode.stderr:
        raise ValueError("Video decode error")
    if not 180 <= seconds <= 300:
        return ["Duration outside requested range"]
    return []
