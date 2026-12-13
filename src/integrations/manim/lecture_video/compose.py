"""Actual section-video durations only. No estimated storyboard subtitle timing."""

import json
import math
import re
import subprocess
from pathlib import Path

from .storage import read, write


def duration(path):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    seconds = float(json.loads(result.stdout)["format"]["duration"])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid clip duration")
    return seconds


def section_cues(metadata, beats):
    metadata = Path(metadata).resolve()
    rows = json.loads(read(metadata))
    # Empty auto-created sections may be present, but no unlabelled rendered content is allowed.
    rows = [row for row in rows if row.get("video")]
    if [row["name"] for row in rows] != [b["id"] for b in beats]:
        raise ValueError("Missing, reordered or unexpected actual cue sections")
    cues, offset = [], 0.0
    for row, beat in zip(rows, beats):
        path = (metadata.parent / row["video"]).resolve()
        if path.parent != metadata.parent:
            raise ValueError("Section path escapes output directory")
        seconds = duration(path)
        cues.append(
            {
                "path": path,
                "start": offset,
                "end": offset + seconds,
                "screen": beat["screen"],
            }
        )
        offset += seconds
    return cues


def timestamp(seconds):
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def subtitle_text(text):
    """Display simple inline math in plain-text SRT; preserve unsupported TeX verbatim."""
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


def compose(cues, out):
    if not cues:
        raise ValueError("No actual rendered cues")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # Copy to deterministic safe filenames, avoiding ffconcat quoting ambiguity on Windows.
    import shutil

    lines, subtitles, offset = [], [], 0.0
    scene_ranges = []
    for i, cue in enumerate(cues, 1):
        path = Path(cue["path"])
        seconds = duration(path)
        name = f"part-{i:04}.mp4"
        shutil.copyfile(path, out / name)
        lines.append(f"file '{name}'")
        subtitles.append(
            f"{i}\n{timestamp(offset)} --> {timestamp(offset + seconds)}\n{subtitle_text(cue['screen'])}\n"
        )
        scene_id = cue.get("scene_id")
        if scene_id:
            if not re.fullmatch(r"[CD][0-9]+", scene_id):
                raise ValueError("Invalid scene label")
            if (
                scene_ranges
                and scene_ranges[-1][0] == scene_id
                and scene_ranges[-1][2] == offset
            ):
                scene_ranges[-1] = (scene_id, scene_ranges[-1][1], offset + seconds)
            else:
                scene_ranges.append((scene_id, offset, offset + seconds))
        offset += seconds
    write(out / "concat.txt", "\n".join(lines))
    encoding = ["-c", "copy"]
    if scene_ranges:
        import os

        font = (
            r"fontfile='C\:/Windows/Fonts/consola.ttf'"
            if os.name == "nt"
            else "font=monospace"
        )
        filters = [
            f"drawtext={font}:text={label}:fontsize=h*22/1080:fontcolor=white@0.62:"
            "x=w*28/1920:y=h-th-h*23/1080:shadowcolor=black@0.65:shadowx=1:shadowy=1:"
            f"enable='gte(t,{start:.6f})*lt(t,{end:.6f})'"
            for label, start, end in scene_ranges
        ]
        encoding = [
            "-vf",
            ",".join(filters),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
        ]
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            "concat.txt",
            *encoding,
            "video.pending.mp4",
        ],
        cwd=out,
        check=True,
        capture_output=True,
        timeout=1800 if scene_ranges else 300,
    )
    measured = duration(out / "video.pending.mp4")
    if abs(measured - offset) > 0.25:
        raise ValueError("Composed duration disagrees with cue durations")
    (out / "video.pending.mp4").replace(out / "video.mp4")
    write(out / "subtitles.srt", "\n".join(subtitles))
    return measured
