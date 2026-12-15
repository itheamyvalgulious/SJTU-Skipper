import json
import socket
import subprocess
import threading
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from queue import Queue
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image

from app import create_app
from config import AppConfig
from core.agent_types import AgentEvent, AgentEventType
from core.context import user_context
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace
from plugins.ask.plugin import AskPlugin
from plugins.llm_core import plugin as llm_plugin
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from tests.support import FakeLLM, seed_authenticated_client
from tests.test_canvas_auth import _verifier
from tests.test_integration import AgentFixture
from tests.test_llm_catalog import ConfigurationRuntime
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
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            yield context.new_page()
        finally:
            browser.close()


@pytest.fixture
def student():
    with user_context("student"):
        yield


@pytest.fixture
def draft(tmp_path, reader_page, student):
    agent = AgentFixture()
    writer = GraphWriter()
    agent.agent = writer
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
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
    with _serve(runtime, reader_page) as url:
        runtime.services.require("settings").set_many(
            {"notes.chunks_enabled": False, "notes.review_enabled": False}
        )
        runtime.services.require("notes").generate("demo")
        assert writer.ready.wait(10), runtime.scheduler.snapshot()
        yield f"{url}?{query}", writer


@contextmanager
def _serve(runtime, page, *, port=0):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()
        server = uvicorn.Server(
            uvicorn.Config(create_app(runtime), log_config=None, access_log=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        runtime.start()
        if page is not None:
            client = TestClient(server.config.app)
            seed_authenticated_client(
                runtime, client, user_id="student", roles={"root", "user"}
            )
            page.context.add_cookies(
                [
                    {"name": k, "value": v, "url": "http://127.0.0.1"}
                    for k, v in client.cookies.items()
                ]
            )
        thread.start()
        try:
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/"
        finally:
            server.should_exit = True
            thread.join(10)
            runtime.stop()
            assert not thread.is_alive()


def _login_runtime(tmp_path):
    return build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin()],
        canvas_verifier=_verifier,
    )


def _submit_login(page, account, status=200):
    page.locator("#login-canvas-token").fill(f"canvas-tok-{account}-secret")
    with page.expect_response("**/api/auth/login") as login:
        page.locator(".login-form [type=submit]").click()
    assert login.value.status == status


def _login(page, account, status=200):
    _submit_login(page, account, status)
    if status == 200:
        page.locator(".connection-dot.connected").wait_for()
    else:
        page.locator(".login-error").wait_for()


def _workspace_link(url):
    pages = [
        {"kind": key, "id": key, "title": key, "props": {}}
        for key in ("personal-settings", "scheduler")
    ]
    query = urlencode(
        {
            "pages": json.dumps(pages),
            "page": "personal-settings",
            "class": "demo",
            "course": "course-a",
            "extra": "a+b & c",
        }
    )
    return f"{url}?{query}#section"


def _address(url):
    parts = urlsplit(url)
    return parts.path, parse_qs(parts.query, keep_blank_values=True), parts.fragment


def _workspace(page):
    page.locator('.page-tab.active[data-page-id="personal-settings"]').wait_for()
    tabs = [
        tab.get_attribute("data-page-id") for tab in page.locator(".page-tab").all()
    ]
    return _address(page.url), tabs


@pytest.mark.parametrize("failure", ["network", "server"])
def test_retry_bootstrap_after_login(reader_page, tmp_path, failure):
    page = reader_page
    with _serve(_login_runtime(tmp_path), None) as url:
        link = _workspace_link(url)
        page.goto(link)
        page.locator(".login-form").wait_for()

        def fail_bootstrap(route):
            if failure == "network":
                route.abort()
            else:
                route.fulfill(status=500)

        page.route("**/api/bootstrap", fail_bootstrap, times=1)
        _submit_login(page, "alice")
        retry = page.get_by_role("alert").get_by_role("button")
        retry.wait_for()
        assert page.url == link
        with page.expect_response("**/api/bootstrap") as bootstrap:
            retry.click()
        assert bootstrap.value.status == 200
        page.locator(".connection-dot.connected").wait_for()
        assert _workspace(page) == (_address(link), ["personal-settings", "scheduler"])


@pytest.mark.parametrize("account", ["alice", "bob"])
def test_restart_requires_login(reader_page, tmp_path, account):
    page = reader_page
    with _serve(_login_runtime(tmp_path), None) as url:
        link = _workspace_link(url)
        page.goto(link)
        _login(page, "alice")
        original = _workspace(page)
        assert original == (_address(link), ["personal-settings", "scheduler"])
        saved = page.url

    with _serve(_login_runtime(tmp_path), None, port=urlsplit(url).port):
        with page.expect_response("**/api/bootstrap") as probe:
            page.locator(".login-form").wait_for()
        assert probe.value.status == 401
        assert page.url == saved

        if account == "bob":
            other = page.context.new_page()
            with other.expect_response("**/api/bootstrap") as bootstrap:
                other.goto(saved)
            assert bootstrap.value.status == 401
            other.locator(".login-form").wait_for()
            assert other.url == saved
            _login(other, "invalid", 401)
            assert other.url == saved
            other.reload()
            other.locator(".login-form").wait_for()
            assert other.url == saved
            _login(other, "alice")
            assert _workspace(other) == original
            other.close()
            page.bring_to_front()

        _login(page, account)
        if account == "alice":
            assert _workspace(page) == original
        else:
            assert page.locator(".page-tab").count() == 0
            assert _address(page.url) == (
                "/",
                {"pages": ["[]"], "extra": ["a+b & c"]},
                "section",
            )

        page.locator('.navbar > button[aria-haspopup="menu"]').click()
        page.get_by_test_id("logout-button").click()
        page.locator(".login-form").wait_for()
        cleared = ("/", {"extra": ["a+b & c"]}, "section")
        assert _address(page.url) == cleared
        page.reload()
        page.locator(".login-form").wait_for()
        assert _address(page.url) == cleared


def test_reconnect_after_network_error(reader_page, tmp_path):
    page = reader_page
    sockets = []
    page.route_web_socket("**/ws", lambda ws: sockets.append(ws.connect_to_server()))
    with _serve(_login_runtime(tmp_path), None) as url:
        page.goto(_workspace_link(url))
        _login(page, "alice")
        original = _workspace(page)
        page.route("**/api/bootstrap", lambda route: route.abort(), times=1)
        with page.expect_event(
            "requestfailed", predicate=lambda req: req.url.endswith("/api/bootstrap")
        ):
            sockets[0].close()
        assert _workspace(page) == original
        with page.expect_response("**/api/bootstrap") as probe:
            page.locator(".connection-dot.connected").wait_for()
        assert probe.value.status == 200
        assert _workspace(page) == original


def test_reconnect_after_account_change(reader_page, tmp_path):
    page = reader_page
    sockets = []
    page.route_web_socket("**/ws", lambda ws: sockets.append(ws.connect_to_server()))
    with _serve(_login_runtime(tmp_path), None) as url:
        other = page.context.new_page()
        other.goto(url)
        other.locator(".login-form").wait_for()
        link = _workspace_link(url)
        page.goto(link)
        _login(page, "alice")
        assert _workspace(page) == (_address(link), ["personal-settings", "scheduler"])

        _login(other, "bob")
        other.close()
        page.bring_to_front()
        with page.expect_response("**/api/bootstrap") as probe:
            sockets[0].close()
        assert probe.value.status == 200
        page.locator(".connection-dot.connected").wait_for()
        page.locator(".navbar").get_by_role("button", name="Bob Li").wait_for()
        assert page.locator(".page-tab").count() == 0
        assert _address(page.url) == (
            "/",
            {"pages": ["[]"], "extra": ["a+b & c"]},
            "section",
        )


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


class LogAgent(WritingAgent):
    def __init__(self):
        super().__init__()
        self.logs = {}
        self.messages = []

    def add(self, session_id, class_id, phase, step_id, members):
        summary = {
            "session_id": session_id,
            "class_id": class_id,
            "phase": phase,
            "step_id": step_id,
        }
        agents = {}
        for address, role in members.items():
            member = session_id if address == "main" else f"{session_id}-{address}"
            agents[member] = {
                "id": member,
                "name": address,
                "can_message": address != "review",
                "role": role,
                "blocks": [
                    {"id": "1", "kind": "text", "status": "completed", "text": member}
                ],
                "metrics": {"model": role},
            }
        self.logs[session_id] = summary, agents

    def list_logs(self):
        return [summary for summary, _ in reversed(tuple(self.logs.values()))]

    def log_phase(self, session_id):
        return self.logs[session_id][0]["phase"]

    def get_log(self, session_id):
        _, agents = self.logs[session_id]
        return {"state": "running", "agents": agents}

    def send_message(self, session_id, agent_id, message):
        self.messages.append((session_id, agent_id, message))
        return {"accepted": True}


@pytest.fixture
def logs(tmp_path, reader_page, student):
    plugin = AgentFixture()
    agent = plugin.agent = LogAgent()
    agent.add(
        "run-a",
        "demo",
        "note",
        "write",
        {
            "review": "note_review",
            "assistant-1": "note_assistant",
            "assistant-2": "note_assistant",
            "main": "note_writer",
        },
    )
    agent.add("run-b", "other", "note", "write", {"main": "note_writer"})
    agent.add(
        "run-c",
        "demo",
        "ask",
        "ask_q1",
        {"main": "ask_research", "review": "note_review"},
    )
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        llm=FakeLLM(),
        plugins=[SettingsPlugin(), plugin, ReaderPlugin(), NotesPlugin(), AskPlugin()],
    )

    def remove(session_id):
        del agent.logs[session_id]
        runtime.bus.emit(
            "agent.log.updated",
            session_id=session_id,
            sessions_changed=True,
            user_id="student",
        )

    with _serve(runtime, reader_page) as url:
        yield url, agent, remove


def _page_url(url, kind, **props):
    item = {"kind": kind, "id": kind, "title": kind, "props": props}
    return (
        url
        + "?"
        + urlencode({"pages": json.dumps([item]), "page": kind, "class": "demo"})
    )


def _open_writer(page):
    page.locator("[data-notes-log-menu]").click()
    page.locator('[data-log-session-id="run-a"]').click()


def _select(page, control, value):
    page.locator(f"[data-log-{control}-select]:visible").click()
    page.get_by_role("listbox").locator(f'[data-option-value="{value}"]').click()


def _active_log(page, session, address="main"):
    member = session if address == "main" else f"{session}-{address}"
    key = f"agent:{session}:{member}"
    tab = page.locator(f'.page-tab.active[data-page-id="{key}"] [role=tab]')
    tab.wait_for()
    section = page.locator(f'.agent-section[data-agent-id="{member}"]:visible')
    section.locator('.block-text[data-status="completed"]').wait_for()
    assert section.locator(".execution-preview").inner_text() == member
    params = parse_qs(urlsplit(page.url).query)
    assert params["class"] == ["other" if session == "run-b" else "demo"]
    assert params["page"] == [key]
    pages = json.loads(params["pages"][0])
    (active,) = [item for item in pages if item["id"] == key]
    assert active["props"] == {"sessionId": session, "agentId": member}
    origin = "other" if session == "run-b" else "demo"
    assert tab.inner_text() == active["title"] == f"{origin} / note / write / {address}"
    return [item["id"] for item in pages]


def test_class_toc(reader_page, logs, tmp_path):
    page = reader_page
    url, _, _ = logs
    page.add_init_script("localStorage.setItem('lecture-agent.tab.right', 'reader')")

    def entry(key, kind):
        return {
            "key": key,
            "title": key,
            "source_kind": kind,
            "phase": "prepare" if kind == "chunk" else "note",
            "step_id": "write" if kind == "draft" else None,
            "path": ("chunks/0002/" if kind == "chunk" else "") + "note_knowledge.md",
            "start": None,
            "end": None,
            "video_ranges": [],
        }

    def documents(route):
        demo = route.request.url.endswith("/demo")
        route.fulfill(
            json={
                "published": [],
                "chunks": [entry("k2", "chunk")] if demo else [],
                "drafts": [entry("k1", "draft")] if demo else [],
            }
        )

    page.route("**/api/reader/documents/*", documents)
    page.route(
        "**/api/reader/content?*",
        lambda route: route.fulfill(
            json={
                "markdown": "# T1\n",
                "readonly": True,
                "qa_items": [],
                "graph_versions": {},
            }
        ),
    )
    pages = [
        {
            "kind": "agent-log",
            "id": s,
            "title": s,
            "props": {"sessionId": s, "agentId": s},
        }
        for s in ("run-a", "run-b")
    ]
    pages.append(
        {
            "kind": "reader",
            "id": "chunk",
            "title": "k2",
            "props": {"classId": "demo", "activeKey": "k2"},
        }
    )
    page.goto(
        url
        + "?"
        + urlencode({"pages": json.dumps(pages), "page": "run-a", "class": "demo"})
    )
    draft = page.locator('[data-heading-id$="-k1-0"]')
    draft.wait_for(timeout=5000)
    page.locator('[data-page-id="run-b"] [role=tab]').click()
    page.wait_for_url("**class=other", timeout=5000)
    page.locator(".reader-toc nav").wait_for(state="detached", timeout=5000)
    page.locator('[data-page-id="chunk"] [role=tab]').click()
    page.locator('[data-heading-id$="-k2-0"]').wait_for(timeout=5000)
    assert parse_qs(urlsplit(page.url).query)["class"] == ["demo"]
    page.locator('[data-page-id="run-a"] [role=tab]').click()
    draft.click(timeout=5000)
    page.locator('.reader-page:visible h1[id$="-k1-0"]').wait_for(timeout=5000)
    page.locator(".reader-toc").screenshot(path=tmp_path / "toc.png")


def test_log_navigation(reader_page, logs, tmp_path):
    page = reader_page
    url, agent, _ = logs
    page.goto(url + "?class=demo")
    _open_writer(page)
    _active_log(page, "run-a")
    _select(page, "session", "run-b")
    _active_log(page, "run-b")
    page.locator(".execution-composer textarea").fill("b-only")
    _select(page, "session", "run-a")
    _active_log(page, "run-a")
    assert page.locator(".execution-composer textarea").input_value() == ""
    for address in ("review", "assistant-1", "assistant-2"):
        _select(page, "member", f"run-a-{address}")
        assert _active_log(page, "run-a", address) == [f"agent:run-a:run-a-{address}"]
        if address == "review":
            page.locator(".execution-composer").wait_for(state="detached")
    page.locator(".agent-log").screenshot(path=tmp_path / "assistant.png")
    page.go_back()
    _active_log(page, "run-a", "assistant-1")
    page.go_forward()
    _active_log(page, "run-a", "assistant-2")
    page.reload()
    _active_log(page, "run-a", "assistant-2")
    page.locator(".execution-composer textarea").fill("m1")
    with page.expect_response("**/api/agent/logs/run-a/message") as sent:
        page.locator('.execution-composer [type="submit"]').click()
    assert sent.value.ok
    assert agent.messages == [("run-a", "run-a-assistant-2", "m1")]
    _open_writer(page)
    keys = ["agent:run-a:run-a-assistant-2", "agent:run-a:run-a"]
    assert _active_log(page, "run-a") == keys
    _select(page, "member", "run-a-assistant-2")
    assert _active_log(page, "run-a", "assistant-2") == keys
    assert page.locator(".page-tab").count() == 2


def test_log_lifetime(reader_page, logs):
    page = reader_page
    url, _, remove = logs
    page.goto(url + "?class=demo")
    _open_writer(page)
    _active_log(page, "run-a")
    delayed = []
    page.route("**/api/agent/logs/run-b", lambda route: delayed.append(route), times=1)
    with page.expect_request("**/api/agent/logs/run-b") as pending:
        _select(page, "session", "run-b")
    _select(page, "session", "run-a")
    _active_log(page, "run-a")
    with page.expect_request_finished(lambda req: req == pending.value):
        delayed[0].continue_()
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
    _active_log(page, "run-a")
    remove("run-a")
    page.locator(".agent-section").wait_for(state="detached")
    assert page.locator(".execution-composer").count() == 0
    page.locator('.page-tab.active[data-page-id="agent:run-a:run-a"]').wait_for()
    _select(page, "session", "run-b")
    _active_log(page, "run-b")
    remove("run-c")
    remove("run-b")
    page.locator("[data-log-session-select]:disabled").wait_for()
    assert (
        page.locator(".agent-section, .execution-composer, .execution-metric").count()
        == 0
    )
    assert page.locator("[data-log-member-select]").is_disabled()


def test_note_markers(reader_page, logs, tmp_path):
    note = PhaseWorkspace(tmp_path, "demo", "note").resolve("note_knowledge.md")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# x\n\na {+b+}\n\n::: fill\nc\n:::\n\n::: extra\nd\n:::\n")
    reader_page.goto(_page_url(logs[0], "reader", classId="demo"))
    document = reader_page.locator(".reader-page .document")
    document.locator("mark.md-fill-inline").wait_for()
    assert document.locator("aside.md-fill").count() == 1
    assert document.locator("aside.md-extra").count() == 1


def test_question_log(reader_page, logs, tmp_path):
    page = reader_page
    url, _, remove = logs
    note = PhaseWorkspace(tmp_path, "demo", "note").resolve("note_knowledge.md")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# x1\n")
    qa = PhaseWorkspace(tmp_path, "demo", "ask").resolve("qa.json")
    qa.parent.mkdir(parents=True, exist_ok=True)
    item = {
        "id": "q1",
        "target_path": note.name,
        "question": "q1",
        "status": "pending",
        "anchor_quote": "x1",
    }
    qa.write_text(json.dumps([item]))
    page.goto(_page_url(url, "reader", classId="demo"))
    inline = page.locator('[data-qa-id="q1"] .agent-log.inline')
    inline.locator('[data-agent-id="run-c"]').wait_for()
    assert inline.get_by_role("combobox").count() == 1
    before = page.url
    inline.locator("[data-log-member-select]").click()
    options = page.get_by_role("option")
    assert set(
        options.evaluate_all("items => items.map(i => i.dataset.optionValue)")
    ) == {"run-c", "run-c-review"}
    page.locator('[data-option-value="run-c-review"]').click()
    inline.locator('[data-agent-id="run-c-review"]').wait_for()
    assert page.url == before
    inline.screenshot(path=tmp_path / "question.png")
    remove("run-c")
    inline.wait_for(state="detached")


def test_assistant_role(reader_page, tmp_path, monkeypatch):
    page = reader_page
    monkeypatch.setattr(llm_plugin, "RuntimeClient", ConfigurationRuntime)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), llm_plugin.LLMPlugin()],
    )
    with _serve(runtime, reader_page) as url:
        page.goto(_page_url(url, "personal-settings"))
        page.locator('[data-category="section:llm"]').click()
        page.locator('[data-llm-tab="roles"]').click()
        role = page.locator('[data-llm-role="note_assistant"]')
        target = role.locator("#llm-role-note_assistant")
        assert target.input_value() == "@note_writer"
        resolved = role.locator("[data-llm-resolved-model]")
        assert resolved.inner_text() == "lecture/example:medium"
        target.fill("opencode/flash")
        with page.expect_response("**/api/llm/configuration") as saved:
            page.locator("[data-settings-save]").click()
        assert saved.value.ok
        selectors = saved.value.json()["selectors"]
        assert selectors["note_assistant"] == "opencode/flash"
        assert selectors["note_writer"] == "lecture/example:medium"
        page.reload()
        page.locator('[data-category="section:llm"]').click()
        page.locator('[data-llm-tab="roles"]').click()
        assert target.input_value() == "opencode/flash"
        assert resolved.inner_text() == "opencode/flash"


def test_admin_permissions(reader_page, tmp_path):
    from plugins.telemetry import TelemetryPlugin

    page = reader_page
    page.set_default_timeout(4000)
    rt = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), TelemetryPlugin()],
    )
    with _serve(rt, page) as url:
        client = TestClient(create_app(rt))
        seed_authenticated_client(rt, client, user_id="student")
        uid = seed_authenticated_client(
            rt, TestClient(client.app), user_id="member", canvas_user_id="2002"
        )
        page.goto(_page_url(url, "system-settings"))
        page.locator("[data-category=telemetry]").click()
        page.locator("#admin-telemetry").wait_for()
        page.locator("[data-category=roles]").click()
        page.locator("#admin-role-name").fill("Auditor-A")
        page.locator("#admin-role-add").click()
        cell = page.locator(
            '#admin-matrix [data-permission="scheduler.state.read"] [data-role=Auditor-A]'
        )
        cell.locator("button").first.click()
        page.locator("[role=listbox] [data-option-value=deny]").click()
        with page.expect_response(
            lambda r: r.url.endswith("/api/admin/roles") and r.request.method == "PUT"
        ) as saved:
            page.locator("[data-settings-save]").click()
        assert saved.value.ok
        page.reload()
        page.locator("[data-category=roles]").click()
        cell.wait_for()
        page.set_viewport_size({"width": 780, "height": 620})
        page.screenshot(path=tmp_path / "admin-matrix.png")
        page.set_viewport_size({"width": 1440, "height": 900})
        page.locator("[data-category=users]").click()
        page.locator("[data-user-id=member] button").click()
        page.locator("input[name=role][value=Auditor-A]").check()
        with page.expect_response("**/users/member/roles") as assigned:
            page.locator("[data-settings-save]").click()
        assert assigned.value.ok
        page.locator("#admin-permissions-toggle").click()
        row = page.locator(
            '#admin-permissions [data-permission="scheduler.state.read"]'
        )
        row.wait_for()
        assert row.locator("[data-source=allow]").inner_text() == "user"
        assert row.locator("[data-source=deny]").inner_text() == "Auditor-A"
        assert rt.central_db.get_user(uid)["roles"] == ["Auditor-A", "user"]
        assert client.put(
            "/api/admin/users/student/roles",
            json={"before": ["root", "user"], "roles": ["user"]},
        ).is_success
        page.locator("[data-category=users]").wait_for(state="detached")
        page.goto(_page_url(url, "system-settings"))
        page.locator(".connection-dot.connected").wait_for()
        assert not page.locator("[data-category]").count()
