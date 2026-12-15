"""Measure Manim sections and concatenate them in storyboard order."""

import errno
import json
import math
import os
import re
import shutil
import subprocess
from concurrent.futures import CancelledError
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from core.scheduler import StepContext

from .storage import read, write


def _run(command, ctx, timeout):
    try:
        if ctx is not None:
            return ctx.run_process(command)
        return subprocess.run(command, capture_output=True, check=True, timeout=timeout)
    except subprocess.CalledProcessError as exc:
        if ctx is not None and ctx.is_cancelled():
            raise CancelledError from exc
        raise ValueError(f"{command[0]} could not process the video") from exc


def probe(path: Path, *, ctx: StepContext | None) -> tuple[float, int, int, str, str]:
    result = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-f",
            "mov",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=duration,width,height,avg_frame_rate,time_base",
            "-of",
            "json",
            str(path),
        ],
        ctx,
        30,
    )
    try:
        (stream,) = json.loads(result.stdout)["streams"]
        seconds = float(stream["duration"])
        width, height = int(stream["width"]), int(stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Missing or invalid video stream") from exc
    if not math.isfinite(seconds) or seconds <= 0 or width <= 0 or height <= 0:
        raise ValueError("Invalid video duration or dimensions")
    return seconds, width, height, stream["avg_frame_rate"], stream["time_base"]


def section_cues(metadata, sections, *, ctx=None):
    """Measure one scene. Its first section starts at zero."""
    metadata = Path(metadata).resolve()
    rows = json.loads(read(metadata))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid Manim section list")
    # Manim can insert empty sections without a video.
    rows = [row for row in rows if row.get("video") is not None]
    if not rows or [row.get("name") for row in rows] != [b["id"] for b in sections]:
        raise ValueError("Missing, reordered or unexpected actual cue sections")
    cues, offset = [], 0.0
    for row, section in zip(rows, sections):
        name = row["video"]
        if not isinstance(name, str) or Path(name).name != name:
            raise ValueError("Invalid section video name")
        path = metadata.parent / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing or invalid section video")
        seconds, _, _, rate, time_base = probe(path, ctx=ctx)
        end = offset + seconds
        cues.append(
            {
                "path": path,
                "start": offset,
                "end": end,
                "screen": section["screen"],
                "clock": (rate, time_base),
            }
        )
        offset = end
    return cues


def timestamp(seconds):
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02}.{ms:03}"


def subtitle_text(text):
    """Display simple inline math in plain text; preserve unsupported TeX verbatim."""
    symbols = {
        "alpha": "α",
        "beta": "β",
        "gamma": "γ",
        "delta": "δ",
        "epsilon": "ε",
        "varepsilon": "ε",
        "theta": "θ",
        "mu": "μ",
        "pi": "π",
        "sigma": "σ",
        "phi": "φ",
        "varphi": "φ",
        "psi": "ψ",
        "omega": "ω",
        "infty": "∞",
        "le": "≤",
        "leq": "≤",
        "ge": "≥",
        "geq": "≥",
        "to": "→",
    }
    symbols["lambda"] = "λ"

    def inline(match):
        body = match[1] if match[1] is not None else match[2]
        body = re.sub(r"\\([A-Za-z]+)", lambda m: symbols.get(m[1], m[0]), body)
        if any(c in body for c in "\\{}^_"):
            return match[0]
        return body

    return re.sub(r"\\\((.*?)\\\)|(?<!\$)\$([^$\n]+)\$(?!\$)", inline, text)


def compose(cues, out, *, ctx: StepContext) -> None:
    """Join measured sections once. Only the two final files leave staging."""
    if not cues:
        raise ValueError("No actual rendered cues")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        staging = Path(temp)
        lines, subtitles = [], ["WEBVTT"]
        offset = 0.0
        # The concat demuxer uses the time base of the first stream for all packets.
        rate, time_base = cues[0]["clock"]
        timescale = time_base.split("/")[1]
        for i, cue in enumerate(cues):
            if ctx.is_cancelled():
                raise CancelledError
            seconds = cue["end"] - cue["start"]
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("Invalid section duration")
            # Never interpolate a source filename into the concat script.
            part = staging / f"part-{i}.mp4"
            if cue["clock"] != (rate, time_base):
                command = [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-xerror",
                    "-i",
                    str(cue["path"]),
                    "-map",
                    "0:v:0",
                ]
                if cue["clock"][0] == rate:
                    command.extend(["-c:v", "copy"])
                else:
                    command.extend(
                        ["-vf", f"fps={rate}", "-c:v", "libx264", "-preset", "veryfast"]
                    )
                _run(
                    [*command, "-video_track_timescale", timescale, str(part)], ctx, 300
                )
            else:
                try:
                    os.link(cue["path"], part)
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
                    shutil.copyfile(cue["path"], part)
            lines.extend((f"file {part.name}", f"duration {seconds:.9f}"))
            end = offset + seconds
            text = subtitle_text(cue["screen"]).strip()
            text = "\n".join(line for line in text.splitlines() if line.strip())
            if not text:
                raise ValueError("Empty subtitle")
            subtitles.append(
                f"{timestamp(offset)} --> {timestamp(end)}\n{escape(text, quote=False)}"
            )
            offset = end

        playlist = staging / "concat.txt"
        write(playlist, "\n".join(lines) + "\n")
        video = staging / "video.mp4"
        _run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(playlist),
                "-map",
                "0:v:0",
                "-c",
                "copy",
                # Manim uses constant-rate H.264. Short sections may lack B-frames.
                # Use one decode clock with x264's two-frame reorder delay throughout.
                "-bsf:v",
                "setts=pts=PTS:dts=(N-2)*DURATION",
                "-movflags",
                "+faststart",
                str(video),
            ],
            ctx,
            300,
        )
        write(out / "subtitles.vtt", "\n\n".join(subtitles) + "\n")
        video.replace(out / "video.mp4")
