import json
import os
import shlex
import subprocess
import venv
from concurrent.futures import CancelledError
from pathlib import Path

import pytest

from core.render_sandbox import find_tool
from plugins.manim.lecture_video import render
from plugins.manim.lecture_video.compose import section_cues

_SCENE = """from manim import Scene, Text, MathTex, DOWN
from lecture_layout import setup

class GeneratedScene(Scene):
    def construct(self):
        setup(self, font="Noto Sans CJK SC")
        self.next_section("S01")
        self.add(Text("数学"))
        self.wait(0.2)
        self.next_section("S02")
        self.add(MathTex("x^2").shift(DOWN))
        self.wait(0.4)
"""


def _active():
    return False


@pytest.mark.parametrize("preview,size", [(True, (854, 480)), (False, (1920, 1080))])
def test_sections(tmp_path, preview, size):
    work = tmp_path / "scene"
    render.render_scene(_SCENE, work, preview=preview, timeout=60, cancelled=_active)
    metadata = work / "sections/GeneratedScene.json"
    sections = [{"id": name, "screen": name} for name in ("S01", "S02")]
    cues = section_cues(metadata, sections)
    assert [cue["end"] for cue in cues] == pytest.approx([0.2, 0.6], abs=0.04)
    assert list(work.iterdir()) == [metadata.parent]
    assert set(metadata.parent.iterdir()) == {metadata, *(cue["path"] for cue in cues)}
    for cue in cues:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-count_frames",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,nb_read_frames",
                "-of",
                "json",
                str(cue["path"]),
            ],
            capture_output=True,
            check=True,
            timeout=15,
        )
        (stream,) = json.loads(result.stdout)["streams"]
        assert (stream["width"], stream["height"]) == size
        assert int(stream["nb_read_frames"]) > 0


@pytest.mark.parametrize("missing", ["manim", "bwrap"])
def test_required_tools(tmp_path, monkeypatch, missing):
    for name in (
        "manim",
        "ffmpeg",
        "ffprobe",
        "fc-match",
        "latex",
        "dvisvgm",
        "bwrap",
        "prlimit",
    ):
        if name != missing:
            (tmp_path / name).symlink_to(find_tool(name))
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError):
        render.check_runtime(_active)


def test_runtime_cache(tmp_path, monkeypatch):
    # A standalone entry point must not expose its siblings to the renderer.
    binary = tmp_path / "bin"
    binary.mkdir()
    marker = binary / "private"
    marker.touch()
    tool = binary / "fc-match"
    real = shlex.quote(str(find_tool("fc-match")))
    tool.write_text(
        f'#!/bin/sh\nset -e\ntest ! -e {shlex.quote(str(marker))}\ntest -z "$RENDER_PRIVATE"\nexec {real} "$@"\n'
    )
    tool.chmod(0o755)
    monkeypatch.setenv("RENDER_PRIVATE", "1")
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    # Use a system tool for the wrapper so the real Manim venv stays mounted.
    first = render.check_runtime(_active)
    assert first["font"] == "Noto Sans CJK SC"
    assert str(tmp_path) not in json.dumps(first)
    first["font"] = ""
    assert render.check_runtime(_active)["font"] == "Noto Sans CJK SC"
    with pytest.raises(CancelledError):
        render.check_runtime(lambda: True)
    tool.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(RuntimeError):
        render.check_runtime(_active)


@pytest.mark.parametrize("env_script", [True, False])
def test_venv_interpreter(tmp_path, monkeypatch, env_script):
    prefix = tmp_path / "venv"
    venv.EnvBuilder(symlinks=True).create(prefix)
    binary = prefix / "bin"
    tool = binary / "manim"
    interpreter = "/usr/bin/env python" if env_script else str(binary / "python")
    tool.write_text(f"#!{interpreter}\nimport sys\nprint(sys.prefix)\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    work = tmp_path / "work"
    work.mkdir()
    result = render._runtime().run("manim", [], work, 10, _active)
    assert Path(result.decode().strip()) == prefix


def test_failed_scene(tmp_path):
    marker = tmp_path / "private"
    marker.touch()
    code = f"""from pathlib import Path
from manim import Scene

class GeneratedScene(Scene):
    def construct(self):
        if not Path({str(marker)!r}).exists():
            raise ValueError(123)
        self.next_section("S01")
        self.wait(0.2)
"""
    with pytest.raises(ValueError) as failure:
        render.render_scene(code, tmp_path, preview=True, timeout=30, cancelled=_active)
    assert isinstance(failure.value.__cause__, subprocess.CalledProcessError)
    assert str(tmp_path) not in str(failure.value)
    assert list(tmp_path.iterdir()) == [marker]


@pytest.mark.parametrize("cancel", [True, False])
def test_interrupt(tmp_path, cancel):
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return cancel and calls >= 4

    with pytest.raises(CancelledError if cancel else subprocess.TimeoutExpired):
        render.render_scene(
            "while True: pass",
            tmp_path,
            preview=True,
            timeout=10 if cancel else 0.1,
            cancelled=cancelled,
        )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("invalid", ["link", "escape", "directory", "metadata", "fifo"])
def test_unsafe_sections(tmp_path, invalid):
    private = tmp_path / "outside.mp4"
    private.touch()
    directory = tmp_path / "attempt"
    folder = directory / "media/sections"
    folder.mkdir(parents=True)
    video = folder / "clip.mp4"
    metadata = folder / "GeneratedScene.json"
    metadata.write_text(
        json.dumps(
            [
                {
                    "name": "S01",
                    "video": str(private) if invalid == "escape" else video.name,
                }
            ]
        )
    )
    if invalid == "link":
        video.symlink_to(private)
    elif invalid == "fifo":
        os.mkfifo(video)
    else:
        video.touch()
    if invalid == "directory":
        folder.rename(tmp_path / "other")
        folder.symlink_to(tmp_path / "other", target_is_directory=True)
    elif invalid == "metadata":
        metadata.rename(tmp_path / "other")
        metadata.symlink_to(tmp_path / "other")
    output = tmp_path / "sections"
    with pytest.raises(ValueError):
        render._sections(directory, output)
    assert not output.exists()
    assert private.exists()
