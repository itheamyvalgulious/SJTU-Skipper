from __future__ import annotations

import re
import stat
import subprocess
from collections.abc import Callable
from concurrent.futures import CancelledError
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from core.render_sandbox import find_tool, run_sandbox

_PREAMBLE = rb"""\documentclass[border=4pt]{standalone}
\usepackage{amsmath,amssymb,tikz,xeCJK}
\setCJKmainfont{FandolSong-Regular.otf}
\begin{document}
"""
_LIMIT = 32 * 1024 * 1024
_TIMEOUT = 30
_SVG = "{http://www.w3.org/2000/svg}"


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
    # TeX source errors start at the matched line, driver failures end the log.
    prefix = f"{tool} failed: "
    budget = 2048 - len(prefix.encode())
    data = text.encode()
    excerpt = data[:budget] if match else data[-budget:]
    return prefix + excerpt.decode("utf-8", "ignore")


def _run(
    work: Path,
    cancelled: Callable[[], bool] | None,
    tool: str,
    *args: str,
) -> None:
    try:
        run_sandbox(
            [str(find_tool(tool)), *args],
            work,
            timeout=_TIMEOUT,
            file_limit=_LIMIT,
            cancelled=cancelled,
        )
    except CancelledError as exc:
        raise ValueError("Rendering cancelled.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{tool} timed out.") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(_diagnostic(tool, exc.output, work)) from exc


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
