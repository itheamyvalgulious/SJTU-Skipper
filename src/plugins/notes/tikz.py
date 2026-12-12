from __future__ import annotations

import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from xml.etree import ElementTree as ET

_PREAMBLE = rb"""\documentclass[border=4pt]{standalone}
\usepackage{amsmath,amssymb,tikz,xeCJK}
\setCJKmainfont{FandolSong-Regular.otf}
\begin{document}
"""
_LIMIT = 32 * 1024 * 1024
_TIMEOUT = 30
_SVG = "{http://www.w3.org/2000/svg}"


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ValueError(f"Cannot find {name} on PATH.")
    # Resolve profile directories, but keep the xelatex name for format selection.
    binary = Path(path)
    return str(binary.parent.resolve() / binary.name)


def _runtime_mounts() -> list[str]:
    mounts = []
    for path in (
        "/nix/store",
        "/usr",
        "/bin",
        "/lib",
        "/lib64",
        "/etc/ld.so.cache",
        "/etc/fonts",
        "/etc/texmf",
        "/var/lib/texmf",
        "/var/cache/fontconfig",
    ):
        mounts.extend(("--ro-bind-try", path, path))
    # XeTeX starts its PDF driver through /bin/sh.
    if not Path("/bin/sh").exists():
        mounts.extend(("--symlink", _tool("bash"), "/bin/sh"))
    return mounts


def _diagnostic(tool: str, tail: bytes, work: Path) -> str:
    text = tail.decode("utf-8", "replace").replace(str(work), "/work")
    location = re.compile(r"(?:\./|/work/)?graph\.tex:(\d{1,10}):")
    if match := location.search(text):
        offset = _PREAMBLE.count(b"\n")
        text = location.sub(
            lambda m: f"graph.tex:{max(1, int(m[1]) - offset)}:", text[match.start() :]
        )
        text = re.sub(
            r"(?m)^l\.(\d{1,10}) ", lambda m: f"l.{max(1, int(m[1]) - offset)} ", text
        )
    text = re.sub(r"/(?:work|tmp)/", "", text).strip()
    return f"{tool} failed: {text}".encode()[:2048].decode("utf-8", "ignore")


def _run(
    work: Path,
    cancelled: Callable[[], bool] | None,
    tool: str,
    *args: str,
) -> None:
    if cancelled and cancelled():
        raise ValueError("Rendering cancelled.")
    executable = _tool(tool)
    command = [
        _tool("prlimit"),
        f"--fsize={_LIMIT}:{_LIMIT}",
        "--",
        _tool("bwrap"),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        *_runtime_mounts(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(work),
        "/work",
        "--chdir",
        "/work",
        "--",
        executable,
        *args,
    ]
    # Keep the log outside the mount. A looping TeX job must not fill a pipe
    # or accumulate unbounded output in the application process.
    with (
        TemporaryFile() as log,
        subprocess.Popen(
            command,
            env={"HOME": "/tmp", "PATH": f"{Path(executable).parent}:/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as proc,
    ):
        deadline = time.monotonic() + _TIMEOUT
        try:
            while True:
                if cancelled and cancelled():
                    raise ValueError("Rendering cancelled.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError(f"{tool} timed out.")
                try:
                    proc.wait(timeout=min(remaining, 0.1) if cancelled else remaining)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            # Bubblewrap kills the PID namespace when its supervisor dies.
            if proc.returncode is None:
                proc.kill()
        if proc.returncode:
            log.seek(max(0, log.seek(0, 2) - 8192))
            raise ValueError(_diagnostic(tool, log.read(), work))


def _check_output(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Invalid {path.suffix} output.")


def _white_background(svg: bytes) -> bytes:
    root = ET.fromstring(svg)
    x, y, width, height = root.attrib["viewBox"].split()
    root.insert(
        0,
        ET.Element(
            _SVG + "rect",
            x=x,
            y=y,
            width=width,
            height=height,
            fill="white",
        ),
    )
    ET.register_namespace("", _SVG[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    return ET.tostring(root, encoding="utf-8")


def render_graph(
    source: bytes, *, cancelled: Callable[[], bool] | None = None
) -> bytes:
    """Compile one UTF-8 TikZ fragment and return the publication SVG."""
    try:
        with TemporaryDirectory() as directory:
            work = Path(directory)
            with (work / "graph.tex").open("wb") as file:
                file.write(_PREAMBLE)
                file.write(source)
                file.write(b"\n\\end{document}\n")
            _run(
                work,
                cancelled,
                "xelatex",
                "-no-shell-escape",
                "-halt-on-error",
                "-interaction=nonstopmode",
                "-file-line-error",
                "graph.tex",
            )
            _check_output(work / "graph.pdf")
            svg = work / "graph.svg"
            svg.unlink(missing_ok=True)
            _run(work, cancelled, "pdftocairo", "-svg", "graph.pdf", svg.name)
            _check_output(svg)
            return _white_background(svg.read_bytes())
    except OSError as exc:
        raise ValueError(f"Cannot render TikZ: {exc.strerror}") from exc


def preview_png(svg: bytes, *, cancelled: Callable[[], bool] | None = None) -> bytes:
    """Rasterize the exact SVG used by the reader."""
    try:
        with TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "graph.svg").write_bytes(svg)
            png = work / "graph.png"
            _run(
                work,
                cancelled,
                "rsvg-convert",
                "--zoom=2",
                # Cover the partial pixels at a fractional viewBox boundary.
                "--background-color=white",
                "-o",
                png.name,
                "graph.svg",
            )
            return png.read_bytes()
    except OSError as exc:
        raise ValueError(f"Cannot preview SVG: {exc.strerror}") from exc
