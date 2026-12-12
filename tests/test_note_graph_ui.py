import json
import socket
import subprocess
import threading
from io import BytesIO
from pathlib import Path
from queue import Queue
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import uvicorn
from PIL import Image

from app import create_app
from config import AppConfig
from core.agent_types import AgentEvent, AgentEventType
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from tests.support import FakeLLM
from tests.test_integration import AgentFixture
from tests.test_note_worker import WritingAgent

GRAPH = "tikz-graphs/region.svg"
MISSING = "tikz-graphs/missing.svg"
SOURCE = "tikz-graphs/region.tex"
GRAPH_URL = f"/api/files/demo/note/{GRAPH}"


class GraphWriter(WritingAgent):
    def __init__(self):
        super().__init__(body=f"![{GRAPH}]({GRAPH})\n\n![{MISSING}]({MISSING})")
        self.ready = threading.Event()
        self.write = threading.Event()
        self.preview = threading.Event()
        self.revise = threading.Event()
        self.preview_revision = threading.Event()
        self.publish = threading.Event()
        self.previews = Queue()

    def run(self, session_id, prompt, on_event=None):
        (session,) = self.sessions
        workspace = session.workspace
        (render,) = self.extensions["diagrams"].tools
        self.ready.set()
        assert self.write.wait(30)
        result = super().run(session_id, prompt, on_event)
        for color, preview in (("red", self.preview), ("blue", self.preview_revision)):
            if color == "blue":
                assert self.revise.wait(30)
            source = (
                r"\begin{tikzpicture}"
                rf"\fill[{color}] (0,0) rectangle (6,2);"
                r"\end{tikzpicture}"
            )
            workspace.write(SOURCE, source)
            on_event(
                AgentEvent(
                    AgentEventType.FILE,
                    session_id,
                    data={"file": SOURCE, "content": source},
                )
            )
            assert preview.wait(30)
            self.previews.put(
                render.handler(
                    {
                        "owner_session_id": session_id,
                        "role": session.role,
                        "parameters": {"name": "region"},
                        "workspace": {
                            name: str(workspace.path(name)) for name in workspace.names
                        },
                    }
                )
            )
        assert self.publish.wait(30)
        return result

    def cancel(self, session_id):
        # Release the worker if an assertion fails while it waits for the browser.
        for gate in (
            self.write,
            self.preview,
            self.revise,
            self.preview_revision,
            self.publish,
        ):
            gate.set()


@pytest.fixture
def reader_page(monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    # Resolve the preinstalled Chromium from the project lock, not a browser cache.
    chromium = subprocess.check_output(
        [
            "nix",
            "build",
            "--no-link",
            "--print-out-paths",
            "--no-update-lock-file",
            "--impure",
            "--expr",
            (
                '(builtins.getFlake ("git+file://" + builtins.toString ./.)).inputs.'
                "nixpkgs.legacyPackages.${builtins.currentSystem}.chromium"
            ),
        ],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
    )
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(
            headless=True, executable_path=Path(chromium.strip()) / "bin/chromium"
        )
        try:
            yield browser.new_page(viewport={"width": 1440, "height": 900})
        finally:
            browser.close()


@pytest.fixture
def draft(tmp_path):
    agent = AgentFixture()
    writer = GraphWriter()
    agent.agent = writer
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path),
        llm=FakeLLM(),
        plugins=[SettingsPlugin(), agent, ReaderPlugin(), NotesPlugin()],
    )
    source = PhaseWorkspace(tmp_path, "demo", "prepare").resolve("transcript.jsonl")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('{"start":0,"end":1,"text":"A rectangular region"}\n')
    runtime.scheduler.create_phase("demo", "prepare", ())
    pages = [
        {
            "id": "reader:demo",
            "kind": "reader",
            "title": "demo",
            "props": {"classId": "demo"},
        }
    ]
    query = urlencode(
        {"pages": json.dumps(pages), "page": "reader:demo", "class": "demo"}
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(
            uvicorn.Config(create_app(runtime), log_config=None, access_log=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        runtime.start()
        thread.start()
        try:
            runtime.services.require("settings").set_many(
                {"notes.chunks_enabled": False, "notes.review_enabled": False}
            )
            runtime.services.require("notes").generate("demo")
            assert writer.ready.wait(10), runtime.scheduler.snapshot()
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/?{query}", writer
        finally:
            server.should_exit = True
            thread.join(10)
            runtime.stop()
            assert not thread.is_alive()


def _alt(page, path):
    page.locator(f'.reader-page img[alt="{path}"]:not([src])').wait_for()


def _pixels(page, color, screenshot=None):
    image = page.locator(".reader-page").get_by_alt_text(GRAPH, exact=True)
    image.evaluate("img => img.decode()")
    image.scroll_into_view_if_needed()
    assert image.evaluate("""img => {
        const box = img.getBoundingClientRect();
        const bounds = img.closest('.document').getBoundingClientRect();
        return box.left >= bounds.left && box.right <= bounds.right &&
            box.top >= 0 && box.bottom <= innerHeight;
    }""")
    pixels = Image.open(BytesIO(image.screenshot(path=screenshot))).convert("RGB")
    width, height = pixels.size
    # The fill reaches every edge of the picture except the white TeX border.
    for x in (width // 10, width // 2, 9 * width // 10):
        for y in (height // 10, height // 2, 9 * height // 10):
            assert pixels.getpixel((x, y)) == color
    for corner in ((2, 2), (width - 3, 2), (2, height - 3), (width - 3, height - 3)):
        assert pixels.getpixel(corner) == (255, 255, 255)


def _is_graph(response):
    return urlsplit(response.url).path == GRAPH_URL


def _check_response(response, *, draft):
    assert response.status == 200
    assert response.headers["content-type"].split(";")[0] == "image/svg+xml"
    params = parse_qs(urlsplit(response.url).query, keep_blank_values=True)
    assert params.pop("step_id", None) == (["write"] if draft else None)
    (version,) = params["v"]
    assert version.isdecimal()
    return version


def test_note_graph_ui(reader_page, draft, tmp_path):
    page = reader_page
    url, writer = draft
    page.goto(url)
    page.locator(".reader-page .document").wait_for()
    writer.write.set()
    _alt(page, GRAPH)

    def preview(gate, color):
        with page.expect_response(_is_graph) as request:
            gate.set()
            result = writer.previews.get(timeout=40)
            assert not result.get("isError"), result["content"]
        version = _check_response(request.value, draft=True)
        _pixels(page, color)
        return version

    first = preview(writer.preview, (255, 0, 0))
    writer.revise.set()
    _alt(page, GRAPH)
    blue = (0, 0, 255)
    assert preview(writer.preview_revision, blue) != first

    # The reader switches to the published note when the draft disappears.
    with page.expect_response(
        lambda res: _is_graph(res) and "step_id" not in urlsplit(res.url).query
    ) as published:
        writer.publish.set()
    _check_response(published.value, draft=False)
    _pixels(page, blue)
    _alt(page, MISSING)
    with page.expect_response(_is_graph) as refreshed:
        page.reload()
    _check_response(refreshed.value, draft=False)
    _alt(page, MISSING)
    for theme, label in (("light", "浅色"), ("dark", "深色")):
        page.get_by_role("combobox", name="主题").click()
        page.get_by_role("option", name=label).click()
        page.locator(f'html[data-theme="{theme}"]').wait_for()
        _pixels(page, blue, tmp_path / f"{theme}.png")
