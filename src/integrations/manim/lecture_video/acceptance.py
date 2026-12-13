"""Mechanical media acceptance; never claims mathematical or visual correctness."""

import json
import re
import subprocess
from pathlib import Path

from .storage import read, write


def check_video(directory, variant=None):
    directory = Path(directory).resolve()
    video, subtitles = directory / "video.mp4", directory / "subtitles.srt"
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    metadata = json.loads(result.stdout)
    stream = next(s for s in metadata["streams"] if s["codec_type"] == "video")
    seconds = float(metadata["format"]["duration"])
    errors = []
    if abs(stream["width"] / stream["height"] - 16 / 9) > 0.005:
        errors.append("Not 16:9")
    if variant:
        low, high = (180, 300) if variant == "concise" else (480, 900)
        if not low <= seconds <= high:
            errors.append("Duration outside requested range")

    def parse(t):
        h, m, s, ms = map(int, re.split("[:,]", t))
        return 3600 * h + 60 * m + s + ms / 1000

    intervals = re.findall(
        r"(\d\d:\d\d:\d\d,\d{3}) --> (\d\d:\d\d:\d\d,\d{3})", read(subtitles)
    )
    end = 0
    for a, b in intervals:
        start, finish = parse(a), parse(b)
        if start < end - 0.01 or finish <= start or abs(start - end) > 0.15:
            errors.append("Subtitle overlap, gap or invalid interval")
        end = finish
    if not intervals or abs(end - seconds) > 0.25:
        errors.append("Subtitle end differs from measured video duration")
    decode = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"],
        capture_output=True,
        timeout=300,
        check=False,
    )
    if decode.returncode or decode.stderr:
        errors.append("Video decode error")
    report = {
        "status": "mechanical_pass" if not errors else "failed",
        "actual_seconds": seconds,
        "resolution": [stream["width"], stream["height"]],
        "subtitle_cues": len(intervals),
        "errors": errors,
        "visual_review": "not_run",
        "mathematical_review": "not_run",
    }
    write(directory / "acceptance.json", report)
    return report
