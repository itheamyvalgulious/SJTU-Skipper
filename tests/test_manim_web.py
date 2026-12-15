from concurrent.futures import CancelledError
from queue import Queue
from threading import Event
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.agent_types import IPCMethod, RuntimeFrameType
from core.permissions import Decision
from core.plugin import Plugin
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.manim import plugin
from plugins.manim.log import record, scene_scope
from plugins.manim.model import MANIM_ROLE, configured_model
from plugins.settings import SettingsPlugin
from tests.support import FakeLLM, seed_authenticated_client
from tests.test_note_graph_ui import _serve, reader_page  # noqa: F401

OUTLINE = "**Z9**\n\nZ10"
CODE = "x = '<b>C02</b>'"
LOG_URL = "**/api/manim/*/log?*"


def catalog(inputs=("text", "image")):
    return {
        "roles": {
            MANIM_ROLE: {"provider": "saved", "model": "v1", "thinkingLevel": "high"}
        },
        "providers": [
            {
                "id": "saved",
                "configured": True,
                "baseUrl": "https://example.invalid",
                "models": [{"id": "v1", "input": list(inputs), "maxTokens": 8192}],
            }
        ],
    }


class VideoLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.started = Event()
        self.cancelled = Event()
        self.sent = Event()
        self.frames = Queue()
        self.preview = True

    def call(self, method, **params):
        assert method == IPCMethod.CATALOG
        return catalog()

    def stream(self, method, *, on_sent, **params):
        assert method == IPCMethod.GENERATE
        assert params["timeout_ms"] == 600_000
        assert params["max_tokens"] == 8192
        self.calls.append((method, params))
        on_sent()
        if self.preview:
            yield {
                "type": RuntimeFrameType.EVENT,
                "name": "llm.delta",
                "data": {"text": "A1"},
            }
        yield {
            "type": RuntimeFrameType.EVENT,
            "name": "llm.reasoning",
            "data": {"text": "R99"},
        }
        self.started.set()
        while isinstance(frame := self.frames.get(timeout=20), str):
            yield {
                "type": RuntimeFrameType.EVENT,
                "name": "llm.delta",
                "data": {"text": frame},
            }
            self.sent.set()
        if frame is not None:
            yield {"type": RuntimeFrameType.RESULT, "result": frame}

    def wait(self):
        assert self.started.wait(5)
        self.started.clear()

    def delta(self, text):
        self.sent.clear()
        self.frames.put(text)
        assert self.sent.wait(5)

    def finish(self, text):
        self.frames.put({"content": text, "finish_reason": "stop"})

    def cancel(self, session_id):
        assert session_id == self.calls[-1][1]["session_id"]
        self.cancelled.set()
        self.frames.put(None)


@pytest.fixture
def videos(tmp_path, monkeypatch):
    llm = VideoLLM()

    class Models(Plugin):
        id = "llm"
        provides = ("llm",)

        def setup(self, ctx):
            ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=1)
            ctx.register_service("llm", llm)

    def generate(ctx, model, run_dir, agents):
        video_model = configured_model(model, ctx)
        video_model.generate("course-understanding", "S99", {"source": "I99"})
        from plugins.manim.log import SceneState, current_log

        log = current_log()
        log.reset_scenes([{"id": "C01"}, {"id": "C02"}])
        with scene_scope("C02"):
            video_model.generate("format-repair", "S98", {})
        for key in ("C01", "C02"):
            log.set_scene(key, SceneState.CACHED)
        with scene_scope("C01"):
            record("preview", "P01")
        with scene_scope("C02"):
            record("final", "F02")
        video = ctx.workspace.path("video.mp4")
        video.parent.mkdir(parents=True, exist_ok=True)
        ctx.run_process(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=320x240:duration=2",
                "-c:v",
                "libx264",
                str(video),
            ]
        )
        ctx.workspace.path("subtitles.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nA\n"
        )

    monkeypatch.setattr(plugin, "generate", generate)
    for uid in ["student", "u-manim"]:
        for name in ["draft", "empty", "other", "current"]:
            folder = tmp_path / "users" / uid / "classes" / name / "phases/note"
            folder.mkdir(parents=True)
            (
                folder
                / (
                    "chunk_note_knowledge.md"
                    if name == "draft"
                    else "note_knowledge.md"
                )
            ).write_text("" if name == "empty" else name)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), Models(), AgentPlugin(), plugin.ManimVideoPlugin()],
    )
    yield runtime, llm
    llm.frames.put(None)


def _lecture(client, name):
    rows = client.get("/api/manim").json()["lectures"]
    return next(row for row in rows if row["id"] == f"class:{name}")


def _finished(client, name):
    deadline = monotonic() + 10
    while (row := _lecture(client, name))["active"] and monotonic() < deadline:
        sleep(0.05)
    assert not row["active"], row
    return row


def _log(client, name, run_id, after=0):
    response = client.get(
        f"/api/manim/class:{name}/log", params={"run_id": run_id, "after": after}
    )
    assert response.status_code == 200
    snapshot = response.json()
    assert snapshot["run_id"] == run_id
    return snapshot


def _notices(runtime, ws):
    # The bus delivers the marker after all preceding notifications.
    runtime.bus.emit("quota.updated", user_id="u-manim", marker=True)
    notices = []
    while True:
        event = ws.receive_json()
        if event["type"] == "quota.updated" and event["payload"].get("marker"):
            return notices
        if event["type"] == "manim.log.updated":
            notices.append(event["payload"])


def test_queue(videos, monkeypatch):
    runtime, llm = videos
    url = "/api/manim"
    with TestClient(create_app(runtime)) as client:
        assert client.get(url).status_code in (401, 403)
        seed_authenticated_client(
            runtime,
            client,
            user_id="u-manim",
            canvas_user_id="99100",
            roles={"user", "root"},
        )

        def start(name):
            return client.post(f"{url}/class:{name}/generate")

        rows = client.get(url).json()["lectures"]
        assert {row["id"]: row["run_id"] for row in rows} == {
            "class:current": None,
            "class:other": None,
        }
        assert start("draft").status_code == 404
        assert start("empty").status_code == 404
        assert start("..").status_code == 400
        assert client.get(f"{url}/class:draft/log?run_id=0").status_code == 404
        assert client.get(f"{url}/class:../log?run_id=0").status_code == 400
        assert _log(client, "current", "0") == {
            "run_id": "0",
            "cursor": 0,
            "scenes": {},
            "blocks": [],
        }

        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "scheduler.updated"
            assert ws.receive_json()["type"] == "quota.updated"
            assert start("current").json() == {"ok": True}
            llm.wait()
            run = _lecture(client, "current")["run_id"]
            assert isinstance(run, str) and run
            runtime.bus.emit(
                "manim.log.updated", user_id="student", class_id="current", run_id="X9"
            )
            notices = _notices(runtime, ws)
            assert notices
            assert all(n == {"class_id": "current", "run_id": run} for n in notices)

        first = _log(client, "current", run)
        (block,) = first["blocks"]
        assert isinstance(block["id"], str) and block["id"]
        assert block == {
            "id": block["id"],
            "status": "streaming",
            "text": "A1",
            "kind": "text",
            "name": "course-understanding",
            "scene_id": None,
            "seconds": None,
            "error": None,
        }
        assert first["cursor"] > 0
        assert start("current").status_code == 409
        assert _log(client, "current", run) == first
        assert _log(client, "current", run, first["cursor"])["blocks"] == []
        assert _log(client, "other", run)["blocks"] == []
        assert start("other").status_code == 200
        assert all(row["active"] for row in client.get(url).json()["lectures"])
        assert len(llm.calls) == 1
        cancel = "/api/scheduler/scopes/class/current/phases/manim/cancel"
        assert client.post(cancel).status_code == 200
        assert llm.cancelled.wait(5)
        llm.wait()
        _finished(client, "current")
        last = _log(client, "current", run, first["cursor"])
        (cancelled,) = last["blocks"]
        assert cancelled["id"] == block["id"]
        assert cancelled["status"] == "cancelled"
        assert cancelled["text"] == "A1"
        assert cancelled["seconds"] >= 0
        assert last["cursor"] > first["cursor"]

        # The only slot belongs to the other lecture. The replacement is queued.
        assert start("current").status_code == 200
        replacement = _lecture(client, "current")["run_id"]
        assert replacement and replacement != run
        assert _log(client, "current", replacement) == {
            "run_id": replacement,
            "cursor": 0,
            "scenes": {},
            "blocks": [],
        }
        other = _lecture(client, "other")["run_id"]
        preview = _log(client, "other", other)
        llm.finish(OUTLINE)
        llm.wait()
        changed = _log(client, "other", other, preview["cursor"])
        outline, code = changed["blocks"]
        assert outline["id"] == preview["blocks"][0]["id"]
        assert outline["status"] == "completed"
        assert outline["text"] == OUTLINE
        assert code["scene_id"] == "C02"
        assert code["status"] == "streaming"
        llm.finish(CODE)
        row = _finished(client, "other")
        assert row["video"], row
        assert client.get(row["video"]).content[4:8] == b"ftyp"
        assert (
            client.get(row["subtitles"]).headers["content-type"].startswith("text/vtt")
        )
        delta = _log(client, "other", other, changed["cursor"])
        final, preview_scene, render = delta["blocks"]
        assert final["id"] == code["id"]
        assert final["text"] == CODE
        assert preview_scene["kind"] == render["kind"] == "activity"
        assert (preview_scene["scene_id"], render["scene_id"]) == ("C01", "C02")
        llm.wait()
        assert _log(client, "current", run)["cursor"] == 0
        llm.frames.put(None)
        assert _finished(client, "current")["video"] is None
        (failed,) = _log(client, "current", replacement)["blocks"]
        assert failed["status"] == "failed"
        assert failed["text"] == "A1"
        assert failed["error"]
        assert len(llm.calls) == 4

        for permission in ("agent.log.read", "manim_video.lecture.read"):
            with monkeypatch.context() as patch:
                patch.setitem(
                    runtime.permissions.roles["user"], permission, Decision.DENY
                )
                response = client.get(
                    f"{url}/class:other/log", params={"run_id": other}
                )
                assert response.status_code == 403
                with client.websocket_connect("/ws") as ws:
                    assert ws.receive_json()["type"] == "scheduler.updated"
                    assert ws.receive_json()["type"] == "quota.updated"
                    notice = {"class_id": "other", "run_id": other}
                    runtime.bus.emit("manim.log.updated", user_id="u-manim", **notice)
                    expected = [notice] if permission == "agent.log.read" else []
                    assert _notices(runtime, ws) == expected
        seed_authenticated_client(
            runtime, client, user_id="student", canvas_user_id="99101"
        )
        assert _log(client, "other", other) == {
            "run_id": other,
            "cursor": 0,
            "scenes": {},
            "blocks": [],
        }
        assert client.get(row["video"]).status_code == 404
        seed_authenticated_client(
            runtime, client, user_id="another", canvas_user_id="99999"
        )
        assert not client.get(url).json()["lectures"]
        missing = client.get(f"{url}/class:other/log", params={"run_id": other})
        assert missing.status_code == 404


def test_retry(videos):
    runtime, llm = videos
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="student")
        assert client.post("/api/manim/class:current/generate").status_code == 200
        llm.wait()
        run = _lecture(client, "current")["run_id"]
        llm.frames.put(
            {"error": {"code": "generation_timeout"}, "finish_reason": "aborted"}
        )
        llm.wait()
        first, retry = _log(client, "current", run)["blocks"]
        assert first["status"] == "failed" and first["error"]
        assert first["text"] == "A1"
        assert retry["id"] != first["id"]
        assert retry["status"] == "streaming"
        llm.preview = False
        llm.finish(OUTLINE)
        llm.wait()
        pending = _log(client, "current", run)["blocks"][-1]
        assert pending["status"] == "running"
        assert pending["text"] == ""
        llm.finish(CODE)
        assert _finished(client, "current")["video"]
        blocks = _log(client, "current", run)["blocks"]
        assert blocks[0] == first
        assert blocks[1]["id"] == retry["id"]
        assert blocks[1]["text"] == OUTLINE
        assert blocks[1]["status"] == "completed"
        assert blocks[2]["id"] == pending["id"]
        assert blocks[2]["status"] == "completed"
        assert blocks[2]["text"] == CODE
        assert len(llm.calls) == 3


def _view(page, icon):
    page.locator('.page-menu [aria-haspopup="menu"]').first.click()
    page.locator(f'[role="menu"] button:has(svg.lucide-{icon})').click()


def _select(page, selector, value):
    page.locator(selector).click()
    page.get_by_role("listbox").locator(f'[data-option-value="{value}"]').click()


def _stream_text(page, text):
    page.wait_for_function(
        """text => document.querySelector(
            '.manim-log details[open][data-status="streaming"] .execution-body pre'
        )?.textContent === text""",
        arg=text,
    )


def _scroll(entries, bottom):
    entries.evaluate(
        """(el, bottom) => new Promise(resolve => {
            el.scrollTop = bottom ? el.scrollHeight : 0;
            requestAnimationFrame(() => requestAnimationFrame(resolve));
        })""",
        bottom,
    )


def test_playback(videos, request, tmp_path):
    runtime, llm = videos
    page = request.getfixturevalue("reader_page")
    page.set_default_timeout(6500)
    with _serve(runtime, page) as url:
        page.goto(url)
        page.locator(".connection-dot.connected").wait_for()
        _view(page, "film")
        _select(page, "#manim-lecture", "class:other")
        submit = page.locator(".manim-page .actions button").first
        submit.click()
        page.locator(".manim-page progress").wait_for()
        llm.wait()
        log = page.locator("details.manim-log[data-run-id]")
        blocks = log.locator("details[data-block-id]")
        entries = log.locator(".entries")
        scene = ".manim-log .scene-select"
        streaming = log.locator('details[data-status="streaming"]')
        preview = streaming.locator(".execution-preview")
        preview.wait_for()
        assert preview.inner_text() == "A1"
        streaming.locator("summary").click()
        _stream_text(page, "A1")
        run = log.get_attribute("data-run-id")
        block_id = streaming.get_attribute("data-block-id")
        assert log.evaluate("el => el.open")
        assert not log.locator(".execution-composer, textarea, [role=combobox]").count()
        text = "A1" + "\nA2" * 60
        llm.delta(text[2:])
        _stream_text(page, text)
        assert preview.text_content() == "A2"
        assert streaming.get_attribute("data-block-id") == block_id
        at_bottom = "el => el.scrollHeight - el.scrollTop - el.clientHeight <= 2"
        assert entries.evaluate("el => el.scrollTop > 0")
        assert entries.evaluate(at_bottom)
        _scroll(entries, False)
        llm.delta("\nA3")
        _stream_text(page, text + "\nA3")
        assert entries.evaluate("el => el.scrollTop") == 0
        _scroll(entries, True)
        with page.expect_response(LOG_URL) as update:
            llm.delta("\nA4\nA5")
        text += "\nA3\nA4\nA5"
        _stream_text(page, text)
        assert entries.evaluate(at_bottom)
        cursor = update.value.json()["cursor"]
        page.screenshot(path=tmp_path / "stream.png")

        _view(page, "list-todo")
        page.locator(".queue-page").wait_for()
        llm.delta("\nA6")
        tab = page.locator('[data-page-id="manim-video"] [role="tab"]')
        with page.expect_response(LOG_URL) as resumed:
            tab.click()
        query = parse_qs(urlsplit(resumed.value.url).query)
        assert query == {"run_id": [run], "after": [str(cursor)]}
        _stream_text(page, text + "\nA6")

        _select(page, "#manim-lecture", "class:current")
        log.wait_for(state="detached")
        llm.delta("\nA7")
        with page.expect_response(LOG_URL) as restored:
            _select(page, "#manim-lecture", "class:other")
        assert parse_qs(urlsplit(restored.value.url).query)["after"] == ["0"]
        streaming.locator("summary").click()
        _stream_text(page, text + "\nA6\nA7")
        assert streaming.get_attribute("data-block-id") == block_id

        _view(page, "list-todo")
        page.locator(".queue-page .phase .actions button:has(svg.lucide-x)").click()
        assert llm.cancelled.wait(5)
        tab.click()
        collapsed = page.locator("details.manim-log:not([open]) > summary")
        collapsed.click(timeout=12000)
        log.locator('details[data-status="cancelled"]').wait_for()
        submit.click()
        page.locator(".manim-page progress").wait_for()
        llm.wait()
        streaming.locator("summary").click()
        _stream_text(page, "A1")
        assert log.get_attribute("data-run-id") != run
        assert blocks.count() == 1
        llm.finish(OUTLINE)
        llm.wait()
        blocks.first.locator(".markdown-view strong").wait_for()
        assert blocks.first.locator(".markdown-view strong").inner_text() == "Z9"
        summary = blocks.first.locator(".execution-preview")
        assert summary.text_content() == OUTLINE.splitlines()[0]
        streaming.locator("summary").click()
        _stream_text(page, "A1")
        llm.finish(CODE)
        page.locator(".manim-page video track").wait_for(
            state="attached", timeout=12000
        )
        page.wait_for_function(
            'document.querySelector("video").textTracks[0]?.cues?.length === 1'
        )
        page.screenshot(path=tmp_path / "video.png")
        collapsed.click()
        log.locator('details.block-activity[data-scene-id="C01"]').wait_for()
        scenes = blocks.evaluate_all("els => els.map(el => el.dataset.sceneId ?? null)")
        assert scenes == [None, "C02", "C01", "C02"]
        code = log.locator('details.block-text[data-scene-id="C02"][open]')
        assert code.locator(".execution-body pre").inner_text() == CODE
        assert code.locator(".markdown-view, .execution-body b").count() == 0
        assert (
            log.locator('details[data-status="completed"] .block-seconds').count() == 4
        )

        def ids():
            return blocks.evaluate_all("els => els.map(el => el.dataset.blockId)")

        order = ids()
        page.locator(scene).click()
        assert page.get_by_role("option").evaluate_all(
            "els => els.map(el => el.dataset.optionValue)"
        ) == ["", "C01", "C02"]
        page.locator('[data-option-value="C02"]').click()
        assert not ids()
        _select(page, scene, "C01")
        assert not ids()
        _select(page, scene, "")
        assert ids() == order
        assert len(llm.calls) == 3

        # A fresh view must recover the completed run without a live notification.
        page.reload()
        _select(page, "#manim-lecture", "class:other")
        collapsed.click()
        blocks.first.wait_for()
        assert ids() == order
        assert not page.locator(".manim-page progress").count()
        controls = ".execution-composer, textarea, [data-log-member-select]"
        assert not log.locator(controls).count()

        runtime.permissions.roles["user"]["agent.log.read"] = Decision.DENY
        page.reload()
        _select(page, "#manim-lecture", "class:other")
        page.locator(".manim-page video track").wait_for(state="attached")
        assert not log.count()
        assert not page.locator(".manim-page [role=alert]").count()


def test_manim_log_permissions(videos, monkeypatch):
    from core.context import user_context

    runtime, llm = videos
    monkeypatch.setattr(llm, "call", lambda *args, **kwargs: {})
    monkeypatch.setattr(llm, "cancel", lambda sid: None)
    monkeypatch.setattr(
        llm, "set_callback_handler", lambda handler: None, raising=False
    )
    with TestClient(create_app(runtime)) as client:
        uid = seed_authenticated_client(runtime, client, user_id="student")
        agent = runtime.services.require("agent")
        with user_context(uid):
            sid = agent.create_session(
                "editor",
                role="manim_editor",
                class_id="other",
                meta={"phase": "manim", "step_id": "generate/C01"},
            ).id
        path = f"/api/agent/logs/{sid}"
        assert client.get(path).status_code == 200
        role = runtime.permissions.roles["user"]
        for permission in (
            "manim_video.lecture.read",
            "agent.log.read",
            "agent.message.send",
        ):
            with monkeypatch.context() as patch:
                patch.setitem(role, permission, Decision.DENY)
                if permission == "manim_video.lecture.read":
                    assert client.get("/api/agent/logs").json() == []
                assert client.get(path).status_code == (
                    200 if permission == "agent.message.send" else 403
                )
                assert (
                    client.post(
                        path + "/message", json={"agent_id": sid, "message": "x"}
                    ).status_code
                    == 403
                )
        with user_context(uid):
            agent.close(sid)


def test_scene_logs(videos, request, monkeypatch, tmp_path):
    from core.context import user_context
    from plugins.manim.log import SceneState, current_log

    runtime, llm = videos
    page = request.getfixturevalue("reader_page")
    page.set_default_timeout(8000)
    ready = Event()
    release = Event()
    sent = []

    def generate(ctx, model, run_dir, agents):
        agent = agents.agent
        log = current_log()
        log.reset_scenes([{"id": "C01"}, {"id": "C02"}])
        log.set_scene("C02", SceneState.CACHED)
        with user_context(ctx.user_id):
            sid = agent.create_session(
                "editor",
                role="manim_editor",
                class_id=ctx.class_id,
                meta={"phase": "manim", "step_id": "generate/C01"},
            ).id
            try:
                with agents.track(sid, "C01", ctx):
                    agent.run(sid, "x")
            finally:
                agent.close(sid)
        raise CancelledError

    def stream(method, **params):
        sid = params["session_id"]
        yield {"type": "event", "name": "agent.run.ready", "data": {}}
        yield {
            "type": "event",
            "name": "agent.subagent",
            "data": {
                "child_id": sid + "-review",
                "role": "manim_review",
                "event": "agent.run.ready",
            },
        }
        ready.set()
        assert release.wait(20)
        yield {"type": "result", "result": {}}

    def call(method, **params):
        if method == IPCMethod.MESSAGE:
            sent.append(params["session_id"])
            return {"accepted": True}
        return {}

    monkeypatch.setattr(plugin, "generate", generate)
    monkeypatch.setattr(llm, "call", call)
    monkeypatch.setattr(llm, "stream", stream)
    monkeypatch.setattr(llm, "cancel", lambda sid: None)
    monkeypatch.setattr(
        llm, "set_callback_handler", lambda handler: None, raising=False
    )
    with _serve(runtime, page) as url:
        try:
            page.goto(url)
            page.locator(".connection-dot.connected").wait_for()
            _view(page, "film")
            _select(page, "#manim-lecture", "class:other")
            page.locator(".manim-page .actions button").first.click()
            assert ready.wait(8)
            log = page.locator(".manim-log")
            selector = ".manim-log .scene-select"
            _select(page, selector, "C01")
            area = log.locator("textarea")
            area.wait_for()
            sid = page.request.get(url + "api/agent/logs").json()[0]["session_id"]
            base = url + "api/agent/logs/" + sid
            assert (
                page.request.post(
                    base + "/message", data={"agent_id": "other", "message": "x"}
                ).status
                == 409
            )
            for target in (sid, sid + "-review"):
                if target != sid:
                    _select(page, ".manim-log [data-log-member-select]", target)
                area.fill("X")
                with page.expect_response(base + "/message"):
                    area.press("Shift+Enter")
            assert sent == [sid, sid + "-review"]
            page.screenshot(path=tmp_path / "scene-live.png")
            _select(page, selector, "C02")
            assert area.count() == 0
            _select(page, selector, "C01")
            area.wait_for()
            with page.expect_response(lambda r: "/log/C01?" in r.url) as archived:
                release.set()
            response = archived.value
            assert response.ok
            assert all(not a["can_message"] for a in response.json()["agents"].values())
            assert page.request.get(response.url + "x").status == 404
            assert (
                page.request.get(response.url.replace("/C01?", "/C02?")).status == 404
            )
            assert page.request.get(base).status == 404
            area.wait_for(state="detached")
            log.locator("[data-log-member-select]").wait_for(state="attached")
        finally:
            release.set()


def test_log_recovery(videos, request):
    runtime, llm = videos
    page = request.getfixturevalue("reader_page")
    page.set_default_timeout(6500)
    with _serve(runtime, page) as url:
        page.goto(url)
        page.locator(".connection-dot.connected").wait_for()
        _view(page, "film")
        _select(page, "#manim-lecture", "class:current")
        page.locator(".manim-page .actions button").first.click()
        llm.wait()
        log = page.locator("details.manim-log[data-run-id]")
        block = log.locator("details[data-block-id]")
        block.locator("summary").click()
        _stream_text(page, "A1")
        run = log.get_attribute("data-run-id")

        # Hold an old response across a change of lecture and a return to the same run.
        delayed = []
        page.route(LOG_URL, lambda route: delayed.append(route), times=1)
        with page.expect_request(LOG_URL) as pending:
            llm.delta("B2")
        _select(page, "#manim-lecture", "class:other")
        log.wait_for(state="detached")
        llm.delta("C3")
        _select(page, "#manim-lecture", "class:current")
        block.locator("summary").click()
        _stream_text(page, "A1B2C3")
        stale = {"run_id": run, "cursor": 0, "blocks": [], "scenes": {}}
        with page.expect_request_finished(lambda req: req == pending.value):
            delayed[0].fulfill(json=stale)
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
        assert block.locator("pre").inner_text() == "A1B2C3"

        page.route(LOG_URL, lambda route: route.fulfill(status=503, json={}), times=1)
        llm.delta("D4")
        alert = page.locator(".manim-page [role=alert]")
        alert.wait_for()
        assert block.locator("pre").inner_text() == "A1B2C3"
        llm.delta("E5")
        _stream_text(page, "A1B2C3D4E5")
        alert.wait_for(state="detached")

        def reset_log(status):
            page.route(
                LOG_URL, lambda route: route.fulfill(status=status, json=stale), times=1
            )

        resets = (403, 404, 200)
        for status in resets:
            reset_log(status)
            llm.delta("F6")
            block.wait_for(state="detached")
            assert not alert.count()
            with page.expect_response(LOG_URL) as recovered:
                llm.delta("G7")
            assert parse_qs(urlsplit(recovered.value.url).query)["after"] == ["0"]
            block.wait_for()
        llm.frames.put(None)
        page.locator("details.manim-log:not([open]) > summary").click(timeout=12000)
        log.locator('details[data-status="failed"] .status').wait_for()
        block.locator("summary").click()
        block.locator(".execution-body .error").wait_for()
        expected = "A1B2C3D4E5" + "F6G7" * len(resets)
        assert block.locator("pre").inner_text() == expected

        # The shared API client ends the session on 401 instead of retrying.
        page.route(LOG_URL, lambda route: route.fulfill(status=401, json={}), times=1)
        with page.expect_response(LOG_URL) as expired:
            runtime.bus.emit(
                "manim.log.updated", user_id="student", class_id="current", run_id=run
            )
        assert expired.value.status == 401
        page.locator(".login-form").wait_for()
        log.wait_for(state="detached")
