import os
import select
import subprocess
from concurrent.futures import CancelledError
from io import BytesIO
from xml.etree import ElementTree as ET

import pytest
from PIL import Image, ImageChops

from core.render_sandbox import find_tool, run_sandbox
from plugins.notes.tikz import _diagnostic, _white_background, preview_png, render_graph

_NEIGHBORHOODS = r"""\usetikzlibrary{arrows.meta}
\begin{tikzpicture}
  \node at (0,1) {邻域 $T_1$};
  \node at (4,1) {分离 $T_2$};
  \draw[blue,thick] (-.4,0) circle (.55) (.4,0) circle (.55);
  \draw[red,thick] (3.4,0) circle (.45) (4.6,0) circle (.45);
  \draw[-{Stealth},thick] (2.6,0) -- (1.4,0);
\end{tikzpicture}""".encode()


def test_driver_error_survives_long_package_log(tmp_path):
    error = b"xdvipdfmx:fatal: Unrecognized paper format: a4"
    message = _diagnostic("xelatex", b"loading package\n" * 300 + error, tmp_path)
    assert message.startswith("xelatex failed: ")
    assert message.endswith(error.decode())
    assert len(message.encode()) <= 2048


def test_system_tools(tmp_path, monkeypatch):
    binary = tmp_path / "xelatex"
    binary.symlink_to("xetex")
    engine = tmp_path / "xetex"
    engine.touch(mode=0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert find_tool("xelatex") == binary
    with pytest.raises(ValueError):
        find_tool("pdftocairo")


@pytest.mark.parametrize("status", [0, 7])
def test_sandbox_log_tail(tmp_path, status):
    script = f"printf '%09000d' 0; printf 'end' >&2; exit {status}"
    argv = [str(find_tool("bash")), "-c", script]

    def run():
        return run_sandbox(argv, tmp_path, timeout=5, file_limit=32768, cancelled=None)

    if status:
        with pytest.raises(subprocess.CalledProcessError) as error:
            run()
        assert error.value.returncode == status
        tail = error.value.output
    else:
        tail = run()
    assert tail == b"0" * 8189 + b"end"


@pytest.mark.parametrize("cancel", [False, True], ids=["timeout", "cancel"])
def test_sandbox_cleanup(tmp_path, cancel):
    # The writer holds the FIFO open until the sandbox process exits.
    fifo = tmp_path / "running"
    os.mkfifo(fifo)
    started = tmp_path / "started"
    script = "exec 3>running; : >started; read -r line <running"
    error = CancelledError if cancel else subprocess.TimeoutExpired
    with os.fdopen(os.open(fifo, os.O_RDONLY | os.O_NONBLOCK), "rb") as reader:
        with pytest.raises(error):
            run_sandbox(
                [str(find_tool("bash")), "-c", script],
                tmp_path,
                timeout=5 if cancel else 1,
                file_limit=32768,
                cancelled=started.exists if cancel else None,
            )
        assert started.exists()
        assert select.select([reader], [], [], 2)[0]
        assert reader.read(1) == b""


def test_rect_only_svg():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 3 10 8">'
        b'<rect width="4" height="5" fill="blue"/></svg>'
    )
    background, shape = ET.fromstring(_white_background(svg))
    assert background.attrib == {
        "x": "-2",
        "y": "3",
        "width": "10",
        "height": "8",
        "fill": "white",
    }
    assert shape.get("fill") == "blue"


def test_neighborhoods(tmp_path):
    sentinel = tmp_path / "sentinel.tex"
    sentinel.write_text(r"\errmessage{File outside work is visible}")
    probe = rf"\IfFileExists{{{sentinel}}}{{\input{{{sentinel}}}}}{{}}"
    svg = render_graph(probe.encode() + _NEIGHBORHOODS)
    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    _, _, width, height = map(float, root.attrib["viewBox"].split())
    assert 170 < width < 200 and 50 < height < 75
    assert root[0].tag == "{http://www.w3.org/2000/svg}rect"
    assert root[0].get("fill") == "white"
    assert float(root[0].attrib["width"]) == width
    assert float(root[0].attrib["height"]) == height
    assert len(root.findall(".//{*}use")) >= 8

    with Image.open(BytesIO(preview_png(svg))) as image:
        assert image.format == "PNG"
        assert image.width == pytest.approx(width * 2 * 96 / 72, abs=2)
        assert image.height == pytest.approx(height * 2 * 96 / 72, abs=2)
        assert image.convert("RGBA").getchannel("A").getextrema() == (255, 255)
        rgb = image.convert("RGB")
    bounds = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white")).getbbox()
    assert bounds is not None
    left, top, right, bottom = bounds
    w, h = rgb.size
    assert all(3 <= gap <= 24 for gap in (left, top, w - right, h - bottom))
    colors = rgb.getcolors(maxcolors=w * h)
    assert colors is not None
    pixels = {color: count for count, color in colors}
    assert pixels[0, 0, 255] > 100
    assert pixels[255, 0, 0] > 100
    # Both labels and the arrow must leave ink in distinct areas.
    for box in (
        (0, 0, w // 2, h // 3),
        (w // 2, 0, w, h // 3),
        (w * 2 // 5, h // 2, w * 3 // 5, h),
    ):
        assert any(rgb.crop(box).convert("L").histogram()[:64])


def test_source_error_uses_fragment_line_numbers():
    with pytest.raises(ValueError) as error:
        render_graph(b"\\begin{tikzpicture}\n\\unknowncommand\n\\end{tikzpicture}")
    message = str(error.value)
    assert "graph.tex:2:" in message
    assert len(message.encode()) <= 2048
    assert "/tmp/" not in message and "/work/" not in message


def test_preview_rejects_invalid_svg():
    with pytest.raises(ValueError):
        preview_png(b"<svg>")


def test_cancel_running_compilation():
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 3

    with pytest.raises(ValueError) as error:
        render_graph(rb"\loop\iftrue\repeat", cancelled=cancelled)
    assert isinstance(error.value.__cause__, CancelledError)
