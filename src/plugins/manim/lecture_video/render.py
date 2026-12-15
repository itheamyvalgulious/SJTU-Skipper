"""Run Manim CE only in the shared Bubblewrap sandbox."""

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from core.render_sandbox import find_tool, run_sandbox

from .compose import section_cues
from .layout import component_context, install_component
from .storage import digest

__all__ = ["check_runtime", "render_scene"]

_PROJECT = Path(__file__).resolve().parent
_FONT = "Noto Sans CJK SC"
_TOOLS = (
    "manim",
    "ffmpeg",
    "ffprobe",
    "latex",
    "dvisvgm",
    "fc-match",
    "bwrap",
    "prlimit",
)
_SYSTEM = (Path("/usr"), Path("/bin"), Path("/lib"), Path("/lib64"), Path("/nix/store"))
_SMOKE = """from manim import Scene, Text, MathTex, DOWN
from lecture_layout import setup

class GeneratedScene(Scene):
    def construct(self):
        setup(self, font="Noto Sans CJK SC")
        self.next_section("S01")
        self.add(Text("中文"), MathTex("x^2").shift(DOWN))
        self.wait(0.2)
"""


@dataclass
class _Runtime:
    tools: dict[str, Path]
    env: dict[str, str]
    roots: tuple[Path, ...]
    fingerprint: str

    def run(self, name, args, directory, timeout, cancelled):
        return run_sandbox(
            [str(self.tools[name]), *args],
            directory,
            timeout=timeout,
            file_limit=1 << 30,
            address_limit=2 << 30,
            cancelled=cancelled,
            roots=self.roots,
            env=self.env,
        )


def _runtime() -> _Runtime:
    tools = {name: find_tool(name) for name in _TOOLS}
    directories = dict.fromkeys(p.parent for p in tools.values())
    watched: dict[str, int] = {}
    roots: set[Path] = set()

    def track(path: Path):
        watched[str(path)] = path.lstat().st_mtime_ns

    def mount(path: Path):
        track(path)
        if not any(path.is_relative_to(parent) for parent in _SYSTEM):
            roots.add(path)

    def executable(path: Path):
        # Preserve the script path and the venv interpreter name, even for links.
        if str(path) in watched:
            return
        target = path.resolve(strict=True)
        for entry in dict.fromkeys((path, target)):
            mount(entry)
            prefix = entry.parent.parent
            cfg = prefix / "pyvenv.cfg"
            if entry.parent.name == "bin" and cfg.is_file():
                mount(prefix)
                track(cfg)
                for line in cfg.read_text(encoding="utf-8").splitlines():
                    key, _, value = line.partition("=")
                    if key.strip() == "home":
                        home = Path(value.strip())
                        if (
                            home.is_absolute()
                            and home.name == "bin"
                            and home != Path("/bin")
                        ):
                            mount(home.parent)
        with target.open("rb") as stream:
            if stream.read(2) != b"#!":
                return
            parts = shlex.split(stream.readline(4096).decode())
        if not parts:
            raise ValueError(f"Missing interpreter for {path.name}")
        interpreter = Path(parts[0])
        if not interpreter.is_absolute():
            raise ValueError("The script interpreter must have an absolute path.")
        executable(interpreter)
        if interpreter.name == "env":
            name = next((arg for arg in parts[1:] if not arg.startswith("-")), None)
            if not name:
                raise ValueError(f"Missing env command for {path.name}")
            command = find_tool(name)
            directories[command.parent] = None
            executable(command)

    for tool in tools.values():
        executable(tool)
    env = {
        "PATH": os.pathsep.join(map(str, directories)),
        "LANG": "C.UTF-8",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
    }
    config = Path(os.environ.get("FONTCONFIG_FILE") or "/etc/fonts/fonts.conf")
    if config.is_relative_to("/nix/store") and ".." not in config.parts:
        env["FONTCONFIG_FILE"] = str(config)
    else:
        config = Path("/etc/fonts/fonts.conf")
    if config.is_file():
        track(config)
        track(config.resolve())
    # Do not bind a file over a symlink inside an already mounted venv.
    mounts = tuple(sorted(p for p in roots if roots.isdisjoint(p.parents)))
    fingerprint = digest(
        {
            "tools": {k: str(v) for k, v in tools.items()},
            "files": watched,
            "env": env,
            "roots": list(map(str, mounts)),
        }
    )
    return _Runtime(tools, env, mounts, fingerprint)


def _resolve() -> _Runtime:
    try:
        return _runtime()
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot locate the Manim runtime: {exc}") from exc


def _sections(directory: Path, output: Path):
    media = directory / "media"
    if media.is_symlink():
        raise ValueError("Invalid media directory")
    matches = list(media.glob("**/sections/GeneratedScene.json"))
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous Manim section metadata")
    metadata = matches[0]
    if any(p.is_symlink() for p in metadata.parents if p.is_relative_to(media)):
        raise ValueError("Invalid section directory")
    info = metadata.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
        raise ValueError("Invalid section metadata")
    rows = json.loads(metadata.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Invalid Manim section list")
    videos = set()
    for row in rows:
        if not row or not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise ValueError("Invalid Manim section")
        name = row.get("video")
        if name is None:
            continue
        if (
            not isinstance(name, str)
            or Path(name).name != name
            or not name.endswith(".mp4")
        ):
            raise ValueError("Invalid section video path")
        path = metadata.parent / name
        if path in videos or path.is_symlink() or not path.is_file():
            raise ValueError("Missing or invalid section video")
        videos.add(path)
    if not videos:
        raise ValueError("No rendered sections")
    # Publish only validated files. Never move an untrusted directory tree.
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp)
        for path in videos:
            path.rename(staging / path.name)
        metadata.rename(staging / metadata.name)
        if output.exists():
            shutil.rmtree(output)
        staging.rename(output)


def _render(
    runtime: _Runtime,
    code: str,
    work: Path,
    preview: bool,
    timeout: float,
    cancelled: Callable[[], bool],
):
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=work) as temp:
        directory = Path(temp)
        (directory / "scene.py").write_text(code, encoding="utf-8")
        install_component(directory, _PROJECT)
        runtime.run(
            "manim",
            [
                "-ql" if preview else "-qh",
                "--save_sections",
                "--disable_caching",
                "--media_dir=/work/media",
                "--resolution",
                "854,480" if preview else "1920,1080",
                "/work/scene.py",
                "GeneratedScene",
            ],
            directory,
            timeout,
            cancelled,
        )
        if cancelled():
            raise CancelledError
        _sections(directory, work / "sections")


_checked: dict[str, str] = {}


def check_runtime(cancelled: Callable[[], bool]) -> dict[str, str]:
    """Check the tools, font, and section output before the first model call."""
    global _checked
    if cancelled():
        raise CancelledError
    runtime = _resolve()
    layout = component_context(_PROJECT)["version"]
    cached = _checked
    if (
        cached.get("fingerprint") == runtime.fingerprint
        and cached.get("layout_version") == layout
    ):
        return cached.copy()
    try:
        with TemporaryDirectory() as temp:
            work = Path(temp)
            version = runtime.run("manim", ["--version"], work, 30, cancelled)
            match = re.search(rb"Manim Community v([\w.+-]+)", version)
            if not match:
                raise ValueError("Manim Community Edition is required.")
            family = runtime.run(
                "fc-match", ["-f", "%{family}", _FONT], work, 30, cancelled
            )
            if _FONT not in family.decode().strip().split(","):
                raise ValueError(f"Missing font: {_FONT}")
            _render(runtime, _SMOKE, work, True, 60, cancelled)
            section_cues(
                work / "sections/GeneratedScene.json", [{"id": "S01", "screen": ""}]
            )
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        detail = (
            exc.output.decode("utf-8", "replace")
            if isinstance(exc, subprocess.CalledProcessError) and exc.output
            else str(exc)
        )
        raise RuntimeError(f"Manim runtime check failed: {detail}") from exc
    result = {
        "renderer": "Manim Community Edition",
        "manim_version": match[1].decode(),
        "font": _FONT,
        "fingerprint": runtime.fingerprint,
        "layout_version": layout,
    }
    _checked = result
    return result.copy()


def render_scene(
    code: str,
    work: Path,
    *,
    preview: bool,
    timeout: float,
    cancelled: Callable[[], bool],
) -> None:
    """Render one attempt. The caller checks the section order against the storyboard."""
    if cancelled():
        raise CancelledError
    runtime = _resolve()
    try:
        _render(runtime, code, work, preview, timeout, cancelled)
    except subprocess.CalledProcessError as exc:
        detail = exc.output.decode("utf-8", "replace")
        if detail.startswith(("bwrap:", "prlimit:")):
            raise RuntimeError(detail) from exc
        # Tracebacks can include the host path of a venv or Nix package.
        detail = re.sub(r'/(?:[^/\s"\']+/)+([^/\s"\']+)', r"\1", detail)
        raise ValueError(detail or "Manim failed to render the scene.") from exc
