from __future__ import annotations

import json
import shutil
import threading

import pytest

from config import load_config
from core.agent_extensions import (
    AgentCompletionHook,
    AgentExtension,
    AgentExtensionTool,
)
from core.agent_types import (
    AgentEventType,
    AgentProfile,
    AgentRole,
    AgentTool,
    IPCMethod,
)
from core.context import require_user_id, user_context
from core.plugin import Plugin
from core.runtime import build_runtime
from core.workspace import FileWorkspace
from plugins.agent import AgentPlugin
from tests.support import FakeLLM, FakeSettings


class ScriptedRuntime(FakeLLM):
    def __init__(self, script=None):
        super().__init__()
        self.script = script
        self.calls = []
        self.runs = []
        self.sessions = {}
        self.cancelled = {}
        self.closed = False

    def call(self, method: IPCMethod, **params):
        self.calls.append((method, params))
        if method == IPCMethod.CREATE_SESSION:
            self.sessions[params["id"]] = params
            self.cancelled[params["id"]] = threading.Event()
            return {"model": "lecture/test"}
        elif method == IPCMethod.CLOSE_SESSION:
            self.sessions.pop(params["session_id"], None)
        return {}

    def cancel(self, session_id):
        self.cancelled[session_id].set()

    def stream(self, method: IPCMethod, **params):
        assert method == IPCMethod.RUN
        self.runs.append(params)
        if self.script:
            yield from self.script(self, params)
        else:
            yield {"type": "event", "name": "agent.delta", "data": {"text": "Answer"}}
            yield {
                "type": "result",
                "result": {"final_message": "Answer", "steps": 1, "total_tokens": 14},
            }

    def close(self):
        self.closed = True


class StubSettingsPlugin(Plugin):
    id = "settings"
    requires = ()

    def __init__(self, settings):
        self.settings = settings

    def setup(self, ctx):
        ctx.register_service("settings", self.settings)


class StubLLMPlugin(Plugin):
    id = "llm"
    requires = ()

    def setup(self, ctx):
        pass


def _make_agent_runtime(
    tmp_path, script=None, settings=None, runtime_type=ScriptedRuntime
):
    llm = runtime_type(script)
    settings = settings or FakeSettings()
    runtime = build_runtime(
        load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml"),
        llm=llm,
        plugins=[StubSettingsPlugin(settings), StubLLMPlugin(), AgentPlugin()],
    )
    runtime.start()
    for uid in ("writer", "alice", "bob", "writer-owner", "student"):
        runtime.central_db.upsert_canvas_user(
            uid,
            login_id=uid,
            display_name=uid,
            canvas_base_url=runtime.config.canvas_base_url,
            canvas_token="test",
            initial_stt=100,
            initial_llm=100000,
            explicit_user_id=uid,
        )
    return runtime, runtime.services.require("agent"), llm, settings


@user_context("writer")
def test_ordered_followups_and_review_approval(tmp_path):
    def script(sdk, params):
        yield {
            "type": "result",
            "result": {
                "final_message": "Stopped",
                "review_passed": True,
            },
        }

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("writer")
        result = agent.run(
            session.id,
            "Stop reviewing",
            follow_ups=["Keep the notes", "Add references"],
        )
        assert sdk.runs[0]["instruction"] == "Stop reviewing"
        assert sdk.runs[0]["follow_ups"] == ["Keep the notes", "Add references"]
        assert result.review_passed is True
    finally:
        runtime.stop()


@user_context("writer")
def test_sessions_use_roles_and_authorized_files(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        source = tmp_path / "source.md"
        source.write_text("complete source")
        profile = AgentProfile(
            name="review",
            role="note_review",
            tools=[AgentTool("read"), AgentTool("grep"), AgentTool("glob")],
        )
        agent.register_extension(
            "review_context",
            AgentExtension(
                id="context",
                roles=("note_review",),
                prompt="Review the source.",
            ),
        )
        agent.register_agent(profile)
        workspace = FileWorkspace({"source.md": source}, readonly=("source.md",))
        session = agent.create_session(
            "review",
            agent="review",
            workspace=workspace,
        )
        declaration = sdk.sessions[session.id]
        assert declaration["role"] == "note_review"
        assert declaration["extensions"]["prompts"] == ["Review the source."]
        assert declaration["files"] == {"source.md": str(source)}
        assert declaration["readonly"] == ["source.md"]
        assert declaration["tools"] == ["read", "grep", "glob"]
        assert agent.list_sessions()[0]["model"] == "lecture/test"

        exported = agent.session_workspace(session.id)
        assert exported is not None
        workspace.register("source.md", tmp_path / "other.md")
        exported.register("source.md", tmp_path / "redirected.md")
        authorized = agent.session_workspace(session.id)
        assert authorized is not None
        assert authorized.path("source.md") == source
        assert authorized.readonly == ("source.md",)
        assert authorized.text("source.md") == "complete source"
    finally:
        runtime.stop()


@user_context("writer")
def test_session_step_ignores_meta(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        session = agent.create_session("chat", meta={"step": "runtime option"})
        assert session.step == 0
        during = []

        def observe(event):
            if event.type == AgentEventType.RUN_STARTED:
                during.append(agent.get_session(session.id).step)

        for _ in range(2):
            assert agent.run(session.id, "Run", on_event=observe).steps == 1
            assert agent.get_session(session.id).step == 1
        assert during == [0, 0]
        assert session.step == 0
        assert sdk.sessions[session.id]["meta"]["step"] == "runtime option"
    finally:
        runtime.stop()


@user_context("writer")
def test_sequential_runs_and_events(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        session = agent.create_session("chat")
        observed = []
        first = agent.run(session.id, "First question", on_event=observed.append)
        second = agent.run(session.id, "Second question")
        assert first.final_message == second.final_message == "Answer"
        assert first.total_tokens == 14
        assert [frame["instruction"] for frame in sdk.runs] == [
            "First question",
            "Second question",
        ]
        assert all(set(frame) == {"session_id", "instruction"} for frame in sdk.runs)
        assert [event.type for event in observed] == [
            "agent.run.started",
            "agent.delta",
            "agent.run.finished",
        ]
        agent.close(session.id)
        assert agent.get_session(session.id) is None
        assert session.id not in sdk.sessions
    finally:
        runtime.stop()


@pytest.mark.parametrize(
    "payload",
    [
        {"finished": False},
        {"event": AgentEventType.RUN_READY},
        {"event": AgentEventType.DELTA},
        {"finished": True},
    ],
)
@user_context("writer")
def test_subagent_events_preserve_run(tmp_path, payload):
    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.subagent",
            "data": {
                "role": "note_review",
                **payload,
                "child_id": params["session_id"] + "-review",
                "step": 9,
                "text": "Review text",
            },
        }
        yield {"type": "result", "result": {"final_message": "Notes complete"}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("writer")
        observed = []
        result = agent.run(session.id, "Write notes", on_event=observed.append)
        assert result.error is None
        assert result.final_message == "Notes complete"
        forwarded = next(item for item in observed if item.type == "agent.subagent")
        for name, value in payload.items():
            assert forwarded.data[name] is value
        assert forwarded.data["child_id"] == session.id + "-review"
        assert forwarded.step == 9
    finally:
        runtime.stop()


@user_context("writer")
def test_file_published_before_callback(tmp_path, monkeypatch):
    text = "# Formula\n\n$$\nf(x) = \"quoted\" + 'nested'\n$$\n"

    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.file",
            "data": {"file": "notes.md", "previous": "old", "content": text},
        }
        yield {"type": "result", "result": {"final_message": "Saved", "steps": 2}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        from contextlib import contextmanager

        guarded = []

        @contextmanager
        def write_guard(target):
            assert target == path
            guarded.append(True)
            try:
                yield
            finally:
                guarded.pop()

        path = tmp_path / "notes.md"
        path.write_text("old")
        write = FileWorkspace.write

        def guarded_write(workspace, logical, content):
            assert guarded
            return write(workspace, logical, content)

        monkeypatch.setattr(FileWorkspace, "write", guarded_write)
        session = agent.create_session("writer", files={"notes.md": path})
        seen = []
        result = agent.run(
            session.id,
            "Save",
            on_event=lambda event: (
                seen.append((path.read_text(), bool(guarded)))
                if event.type == "agent.file"
                else None
            ),
            write_guard=write_guard,
        )
        assert not result.error
        assert seen == [(text, False)]
        assert path.read_text() == text
    finally:
        runtime.stop()


@user_context("writer")
def test_workspace_selectors(tmp_path):
    root = tmp_path / "draft"
    key, name = "graphs/*.tex", "graphs/My figure.2.tex"
    fixed = tmp_path / "note.md"
    fixed.write_text("old")
    workspace = FileWorkspace({key: root, "note.md": fixed})
    assert workspace.resolve(name) == (root / "My figure.2.tex", False, True)
    assert workspace.resolve("note.md") == (fixed, False, False)
    assert name in workspace and workspace.names == ("note.md",)
    for invalid in (
        key,
        "graphs/a.svg",
        "graphs/sub/a.tex",
        "graphs/../a.tex",
        "graphs/./a.tex",
        "graphs//a.tex",
        "/graphs/a.tex",
        r"graphs\a.tex",
    ):
        assert invalid not in workspace
    for invalid in ("**/*.tex", "graphs/a*.tex", "graphs/*.*", "graphs/*", name):
        with pytest.raises(ValueError):
            workspace.register(invalid, root)
    with pytest.raises(ValueError):
        FileWorkspace({name: root / "My figure.2.tex", key: root})
    with pytest.raises(PermissionError):
        workspace.delete("note.md")
    workspace.write(name, "source")
    (root / "sub").mkdir()
    (root / "sub/a.tex").write_text("nested")
    (root / "a.svg").write_text("preview")
    (root / "link.tex").symlink_to(fixed)
    assert set(workspace.names) == {name, "note.md"}
    assert "graphs/link.tex" not in workspace
    with pytest.raises(ValueError):
        workspace.write("graphs/link.tex", "bad")
    assert fixed.read_text() == "old"
    readonly = FileWorkspace({key: root}, readonly=[key]).copy()
    assert readonly.readonly == (key,)
    assert readonly.to_dict() == {key: root}
    assert readonly.resolve(name) == (workspace.path(name), True, False)
    assert readonly.text(name) == "source"
    with pytest.raises(PermissionError):
        readonly.write(name, "bad")
    with pytest.raises(PermissionError):
        readonly.delete(name)
    workspace.delete(name)
    assert name in readonly and not readonly.names


@user_context("writer")
def test_publish_workspace_changes(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from core.file_access import publication_lock
    from plugins.notes.prompts import NOTE_HEADERS

    root = tmp_path / "graphs"
    root.mkdir()
    source = tmp_path / "source.md"
    source.write_text("lecture")
    files = {"source.md": source, "tikz-graphs/*.tex": root}
    for name, text in NOTE_HEADERS.items():
        files[name] = tmp_path / name
        files[name].write_text(text)
    note = next(iter(NOTE_HEADERS))
    first = "tikz-graphs/a.tex"
    second = "tikz-graphs/b.tex"
    (root / "a.tex").write_text("old")
    workspace = FileWorkspace(files, readonly=["source.md"])
    operations = [
        (note, {"previous": NOTE_HEADERS[note], "content": "new note"}),
        (first, {"previous": "old", "content": "new"}),
        (second, {"content": ""}),
        (second, {"previous": "", "deleted": True}),
        (first, {"previous": "new", "deleted": True}),
        (second, {"content": "new"}),
        (second, {"previous": "new", "deleted": True}),
    ]
    seen = []
    guarded = []

    @contextmanager
    def guard(target):
        assert target == files[note]
        guarded.append(target)
        yield

    @contextmanager
    def lock(directory):
        assert directory == root
        with publication_lock(directory):
            guarded.append(directory)
            yield

    monkeypatch.setattr("plugins.agent.plugin.publication_lock", lock)

    def script(sdk, params):
        for logical, delta in operations:
            yield {
                "type": "event",
                "name": "agent.file",
                "data": {"file": logical, "path": str(source), **delta},
            }
        yield {"type": "result", "result": {"steps": 1}}

    def observe(event):
        if event.type == AgentEventType.FILE:
            logical = event.data["file"]
            target = workspace.path(logical)
            assert event.data["path"] == str(target)
            seen.append((logical, target.read_text() if target.exists() else None))

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, script)
    try:
        writer = agent.create_session("writer", workspace=workspace)
        assert sdk.sessions[writer.id]["files"]["tikz-graphs/*.tex"] == str(root)
        result = agent.run(writer.id, "Edit", write_guard=guard, on_event=observe)
        assert not result.error
        assert seen == [(name, delta.get("content")) for name, delta in operations]
        assert guarded == [files[note], *([root] * (len(operations) - 1))]
        assert source.read_text() == "lecture"
        assert set(workspace.names) == {*NOTE_HEADERS, "source.md"}
    finally:
        runtime.stop()


@pytest.mark.parametrize(
    "logical,existing,delta",
    [
        ("g/a.tex", "external", {"content": "new"}),
        ("g/a.tex", "external", {"previous": "old", "deleted": True}),
        ("g/a.tex", None, {"previous": "", "content": "new"}),
        ("g/a.tex", None, {"previous": "old", "deleted": True}),
        ("g/a.tex", "old", {"deleted": True}),
        ("g/sub/a.tex", None, {"content": "new"}),
        ("g/a.svg", None, {"content": "new"}),
        ("note.md", "old", {"previous": "old", "deleted": True}),
        ("note.md", "old", {"content": "new"}),
    ],
)
@user_context("writer")
def test_reject_invalid_file_delta(tmp_path, logical, existing, delta):
    root = tmp_path / "g"
    root.mkdir()
    target = tmp_path / logical
    if existing is not None:
        target.write_text(existing)

    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.file",
            "data": {"file": logical, **delta},
        }
        yield {"type": "result", "result": {}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session(
            "writer", files={"g/*.tex": root, "note.md": tmp_path / "note.md"}
        )
        assert agent.run(session.id, "Write").error
        assert (target.read_text() if target.exists() else None) == existing
    finally:
        runtime.stop()


@user_context("writer")
def test_external_change_is_preserved(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("original")

    def script(sdk, params):
        path.write_text("external change")
        yield {
            "type": "event",
            "name": "agent.file",
            "data": {
                "file": "notes.md",
                "previous": "original",
                "content": "model change",
            },
        }

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("writer", files={"notes.md": path})
        result = agent.run(session.id, "Edit")
        assert result.error
        assert path.read_text() == "external change"
    finally:
        runtime.stop()


@pytest.mark.parametrize("logical", ["source.md", "unauthorized.md"])
@user_context("writer")
def test_reject_readonly_and_unknown_files(tmp_path, logical):
    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.file",
            "data": {"file": logical, "content": "overwritten"},
        }
        yield {"type": "result", "result": {"final_message": "Saved"}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        source = tmp_path / "source.md"
        source.write_text("original")
        session = agent.create_session(
            "reader",
            workspace=FileWorkspace({"source.md": source}, readonly=("source.md",)),
        )
        error = agent.run(session.id, "Read").error
        assert error
        assert source.read_text() == "original"
        assert not (tmp_path / "unauthorized.md").exists()
    finally:
        runtime.stop()


@user_context("writer")
def test_incomplete_runtime_stream_is_failure(tmp_path):
    def script(sdk, params):
        if params["instruction"] == "Run":
            yield {
                "type": "event",
                "name": "agent.delta",
                "data": {"text": "unfinished"},
            }
        else:
            yield {"type": "result", "result": {"final_message": "Recovered"}}

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("chat")
        failure = agent.run(session.id, "Run")
        assert failure.error
        assert agent.run(session.id, "Retry").final_message == "Recovered"
        assert [
            params["id"]
            for method, params in sdk.calls
            if method == IPCMethod.CREATE_SESSION
        ] == [session.id, session.id]
    finally:
        runtime.stop()


@user_context("writer")
def test_cancel_stops_active_runtime_run(tmp_path):
    started = threading.Event()

    def script(sdk, params):
        started.set()
        assert sdk.cancelled[params["session_id"]].wait(3)
        yield {"type": "result", "result": {"error": "cancelled"}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("chat")
        outcomes = []

        @user_context("writer")
        def run():
            outcomes.append(agent.run(session.id, "Run"))

        thread = threading.Thread(target=run)
        thread.start()
        assert started.wait(3)
        assert agent.run(session.id, "Concurrent").error
        agent.cancel(session.id)
        thread.join(3)
        assert not thread.is_alive()
        assert len(outcomes) == 1
        assert outcomes[0].error
        assert not agent.message(session.id, "Too late")["accepted"]
    finally:
        runtime.stop()


@user_context("writer")
def test_run_preserves_failure_when_cancel_fails(tmp_path):
    def fail(sdk, params):
        raise RuntimeError("runtime exited")
        yield

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, fail)
    session = agent.create_session("failure")

    def cancel(session_id):
        raise RuntimeError("cancel transport failed")

    sdk.cancel = cancel
    try:
        result = agent.run(session.id, "Run")
        assert result.error
        with pytest.raises(RuntimeError):
            agent.close(session.id)
        assert agent.get_session(session.id) is None
        assert session.id not in sdk.sessions
    finally:
        runtime.stop()


@user_context("writer")
def test_runtime_json_survives_restart(tmp_path):
    from agent_runtime.client import RuntimeClient

    if shutil.which("bun") is None:
        pytest.skip("Bun is required for the runtime")
    client = RuntimeClient(tmp_path)
    client.register_role("ask", "ask_instant", "快速问答")
    try:
        client.call(IPCMethod.INFO)
        directory = client.runtime_dir
        client.call(IPCMethod.CREDENTIALS, provider="deepseek", key="test-key")
        client.call(IPCMethod.ROLE_SET, role="ask_instant", selector="@default")
        saved = json.loads(
            (tmp_path / "users" / "writer" / "settings.json").read_text()
        )
        assert saved["llm.roles"]["ask_instant"] == "@default"
        auth_file = tmp_path / "runtime" / "auth.json"
        credentials = json.loads(auth_file.read_text())
        assert credentials["llm"]["uwriter_deepseek"]["key"] == "test-key"
        assert auth_file.stat().st_mode & 0o777 == 0o600
        assert directory.stat().st_mode & 0o777 == 0o700
    finally:
        client.close()
    assert directory.is_dir()
    replacement = RuntimeClient(tmp_path)
    replacement.register_role("ask", "ask_instant", "快速问答")
    try:
        restored = replacement.call(IPCMethod.INFO)
        assert replacement.runtime_dir == directory
        assert not saved.get("llm.models", {}).get("providers")
        assert restored["roles"]["ask_instant"] == restored["roles"]["default"]
        assert (
            json.loads((replacement.runtime_dir / "bootstrap.json").read_text())[
                "credentials"
            ]
            == credentials["llm"]
        )
    finally:
        replacement.close()


@user_context("writer")
def test_runtime_clears_workspaces_after_child_exit(tmp_path):
    from agent_runtime.client import RuntimeClient

    if shutil.which("bun") is None:
        pytest.skip("Bun is required for the runtime")
    client = RuntimeClient(tmp_path)
    try:
        client.call(IPCMethod.INFO)
        directory = client.runtime_dir
        client.call(IPCMethod.CREATE_SESSION, id="writer")
        assert (directory / "workspaces" / "writer").is_dir()
        client._process.terminate()
        client._process.wait(timeout=5)
        client.call(IPCMethod.INFO)
        assert client.runtime_dir == directory
        assert not (directory / "workspaces" / "writer").exists()
        with pytest.raises(RuntimeError):
            client.call(IPCMethod.RUN, session_id="writer", instruction="Continue")
    finally:
        client.close()


@user_context("writer")
def test_cleanup_does_not_start_runtime(tmp_path, monkeypatch):
    from agent_runtime.client import RuntimeClient

    client = RuntimeClient(tmp_path)

    def start():
        raise AssertionError("Cleanup restarted the runtime")

    monkeypatch.setattr(client, "_start", start)
    client.cancel("completed")
    client.call(IPCMethod.CLOSE_SESSION, session_id="completed")
    assert client._process is None


@user_context("writer")
def test_execution_updates_session_model(tmp_path):
    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.execution",
            "data": {"metrics": {"model": "resolved-model"}},
        }
        yield {"type": "result", "result": {"final_message": "Answer"}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    try:
        session = agent.create_session("chat")
        result = agent.run(session.id, "Question")
        assert not result.error
        assert agent.list_sessions()[0]["model"] == "resolved-model"
    finally:
        runtime.stop()


@user_context("writer")
def test_message_bypasses_run_lock(tmp_path):
    started = threading.Event()
    release = threading.Event()

    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.run.ready",
            "data": {"session_id": params["session_id"]},
        }
        started.set()
        assert release.wait(3)
        yield {"type": "result", "result": {"final_message": "continued"}}

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, script)
    original = sdk.call
    messages = []

    def call(method, **params):
        if method == IPCMethod.MESSAGE:
            messages.append(params)
            release.set()
            return {"accepted": True}
        return original(method, **params)

    sdk.call = call
    session = agent.create_session("writer")
    observed = []

    @user_context("writer")
    def run():
        agent.run(session.id, "start", on_event=observed.append)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert started.wait(3)
        assert agent.message(session.id, "first\nsecond") == {"accepted": True}
        thread.join(3)
        assert not thread.is_alive()
        assert messages == [{"session_id": session.id, "message": "first\nsecond"}]
        assert any(
            event.type == "agent.run.ready" and event.session_id == session.id
            for event in observed
        )
        assert not sdk.cancelled[session.id].is_set()
        assert agent.message(session.id + "-review", "review detail")["accepted"]
        assert messages[-1]["session_id"] == session.id + "-review"
        assert not agent.message("unknown-review", "review detail")["accepted"]
    finally:
        release.set()
        thread.join(3)
        runtime.stop()


@user_context("writer")
def test_message_rejects_invalid_or_closed(tmp_path, monkeypatch):
    from agent_runtime.client import RuntimeClient

    runtime, agent, _, _ = _make_agent_runtime(tmp_path)
    try:
        assert not agent.message("unknown", "hello")["accepted"]
        assert not agent.message("unknown", " \n ")["accepted"]
        client = RuntimeClient(tmp_path)
        monkeypatch.setattr(
            client, "_start", lambda: pytest.fail("Message started a process")
        )
        session = agent.create_session("completed")
        with monkeypatch.context() as patch:
            patch.setattr(agent, "_runtime", client)
            result = agent.message(session.id, "hello")
        assert not result["accepted"]
        assert client._process is None
    finally:
        runtime.stop()


class CallbackRuntime(ScriptedRuntime):
    def set_callback_handler(self, handler):
        self.callback_handler = handler


def _custom_tool(name="lookup", handler=None):
    return AgentExtensionTool(
        name=name,
        description="Read a plugin value.",
        parameters={"type": "object", "properties": {}},
        handler=handler
        or (
            lambda context: {
                "content": [{"type": "text", "text": "value"}],
                "details": {},
            }
        ),
    )


@user_context("writer")
def test_note_tool_permissions(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from core import video_frames
    from core.scheduler import GroupChannel, StepContext, StepWorkspace
    from core.scheduler.models import CancellationEvent
    from plugins.notes import diagrams
    from plugins.notes.pipeline import NotesPipeline
    from tests.support import plugin_context

    runtime, agent, sdk, settings = _make_agent_runtime(
        tmp_path, runtime_type=CallbackRuntime
    )
    requests = []

    def recording_path(class_id, number):
        requests.append((class_id, number))
        return tmp_path / "video"

    ctx = plugin_context(
        tmp_path,
        "notes",
        services={
            "agent": agent,
            "settings": settings,
            "input": SimpleNamespace(recording_path=recording_path),
        },
        llm=sdk,
    )
    pipeline = NotesPipeline()
    pipeline.setup(ctx)
    monkeypatch.setattr(video_frames, "nearest_frame", lambda path, ms: (ms, b"png"))
    monkeypatch.setattr(diagrams, "render_graph", lambda source, **kw: b"svg:" + source)
    monkeypatch.setattr(diagrams, "preview_png", lambda svg, **kw: svg)
    try:
        with StepWorkspace(tmp_path, "demo", "note", "write") as workspace:
            state = diagrams.Diagrams(
                StepContext(
                    workspace.user_id,
                    workspace.scope,
                    "note",
                    "write",
                    "write",
                    workspace,
                    GroupChannel(),
                    CancellationEvent(),
                ),
                lambda: None,
            )
            writer = agent.create_session(
                "writer",
                role="note_writer",
                class_id="demo",
                files={"tikz-graphs/*.tex": state.root},
                meta={
                    "review": {"role": "note_review", "targets": [], "sources": []},
                    "assistant": {"role": "note_assistant", "limit": 1, "system": "a"},
                },
            )
            pipeline._diagrams[writer.id] = state
            chunk = agent.create_session("chunk", role="note_chunk", class_id="demo")
            logical = "tikz-graphs/example.tex"
            live = state.root / "example.tex"
            live.write_bytes(b"current")
            snapshot = tmp_path / "snapshot.tex"
            snapshot.write_bytes(b"frozen")

            def call(role, name, files=None):
                session_id = {
                    "note_writer": writer.id,
                    "note_review": writer.id + "-review",
                    "note_assistant": writer.id + "-assistant-1",
                    "note_chunk": chunk.id,
                }[role]
                return sdk.callback_handler(
                    {
                        "session_id": session_id,
                        "role": role,
                        "kind": "tool",
                        "name": name,
                        "arguments": {
                            "owner_session_id": "untrusted",
                            "class_id": "untrusted",
                            "workspace": files or {},
                            "parameters": {"name": "example"}
                            if name == "render_tikz"
                            else {"video_number": 2, "timestamp_ms": 42},
                        },
                    }
                )

            for role in ("note_review", "note_chunk"):
                with pytest.raises(PermissionError):
                    call(role, "get_video_frame")
            with pytest.raises(PermissionError):
                call("note_chunk", "render_tikz")
            assert not requests
            assert (
                call("note_writer", "get_video_frame")["details"]["timestamp_ms"] == 42
            )
            call("note_assistant", "get_video_frame")
            assert requests == [("demo", 2)] * 2
            call("note_assistant", "render_tikz", {logical: str(live)})
            assert live.with_suffix(".svg").read_bytes() == b"svg:current"
            current = call("note_writer", "render_tikz", {logical: str(live)})
            assert current["details"] == {"file": logical, "ok": True}
            assert live.with_suffix(".svg").read_bytes() == b"svg:current"
            live.unlink()
            state.changed(logical)
            review = call("note_review", "render_tikz", {logical: str(snapshot)})
            assert review["details"] == {"file": logical, "ok": True}
            assert review["content"] != current["content"]
            assert not live.with_suffix(".svg").exists()
            with pytest.raises(PermissionError):
                call("note_review", "render_tikz", {"outside.tex": str(snapshot)})
            state.close()
    finally:
        pipeline.teardown()
        runtime.stop()


@user_context("student")
def test_assistant_callbacks(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    try:
        agent.register_extension(
            "notes",
            AgentExtension(
                id="ctx",
                roles=("note_assistant",),
                context=lambda role: f"{role}:{require_user_id()}",
            ),
        )
        config = {"role": "note_assistant", "limit": 1, "system": "a"}
        with user_context("writer-owner"):
            writer = agent.create_session(
                "w", role="note_writer", meta={"assistant": config}
            )
        disabled = agent.create_session("d", role="note_writer")
        assert "assistant" not in sdk.sessions[disabled.id]["extensions"]
        assert sdk.sessions[writer.id]["extensions"]["assistant"]["context"]
        agent.unregister_extensions("notes")

        def context(child, role="note_assistant"):
            return sdk.callback_handler(
                {
                    "session_id": child,
                    "role": role,
                    "kind": "context",
                    "name": "context",
                    "arguments": {},
                }
            )

        child = writer.id + "-assistant-2"
        with user_context("other"):
            assert context(child) == "note_assistant:writer-owner"
            assert require_user_id() == "other"
        with pytest.raises(PermissionError):
            context(child, "note_writer")
        with pytest.raises(PermissionError):
            context(disabled.id + "-assistant-1")
        for index in ("0", "01", "-1", "1x"):
            with pytest.raises(KeyError):
                context(writer.id + "-assistant-" + index)
        with user_context("writer-owner"):
            agent.close(writer.id)
        with pytest.raises(KeyError):
            context(child)
    finally:
        runtime.stop()


@user_context("writer")
def test_extensions_are_role_scoped(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    seen = []
    tool = _custom_tool(
        handler=lambda context: (
            seen.append(context)
            or {"content": [{"type": "text", "text": "found"}], "details": {"count": 1}}
        )
    )
    try:
        agent.register_extension(
            "search",
            AgentExtension(
                id="context",
                roles=("ask_research",),
                prompt="Read plugin context.",
                tools=(tool,),
            ),
        )
        plain = agent.create_session("plain")
        research = agent.create_session(
            "research", role="ask_research", tools=["lookup"]
        )
        assert plain.role == AgentRole.DEFAULT
        assert research.role == "ask_research"
        assert sdk.sessions[plain.id]["extensions"]["tools"] == []
        declaration = sdk.sessions[research.id]
        assert declaration["tools"] == ["lookup"]
        assert declaration["extensions"]["tools"] == [tool.descriptor()]
        assert declaration["extensions"]["prompts"] == ["Read plugin context."]
        request = {
            "session_id": research.id,
            "role": "ask_research",
            "kind": "tool",
            "name": "lookup",
            "arguments": {"parameters": {"query": "formula"}, "workspace": {}},
        }
        assert sdk.callback_handler(request)["details"] == {"count": 1}
        assert seen == [
            {
                "session_id": research.id,
                "owner_session_id": research.id,
                "class_id": None,
                "role": "ask_research",
                "workspace": {},
                "parameters": {"query": "formula"},
            }
        ]
        with pytest.raises(PermissionError):
            sdk.callback_handler({**request, "role": "default"})
        with pytest.raises(PermissionError):
            sdk.callback_handler({**request, "session_id": plain.id, "role": "default"})
    finally:
        runtime.stop()


@user_context("writer")
def test_dynamic_context_role_scoped(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    current = "first"
    try:
        agent.register_extension(
            "preference",
            AgentExtension(
                id="student",
                roles=("ask_research", "note_review"),
                context=lambda role: f"{role}: {current}",
            ),
        )
        ask = agent.create_session("ask", role="ask_research")
        note = agent.create_session(
            "note", role="note_writer", meta={"review": {"role": "note_review"}}
        )
        assert sdk.sessions[ask.id]["extensions"]["context"] is True
        assert "context" not in sdk.sessions[note.id]["extensions"]
        assert sdk.sessions[note.id]["extensions"]["reviewer"]["context"] is True
        request = {
            "session_id": ask.id,
            "role": "ask_research",
            "kind": "context",
            "name": "context",
            "arguments": {},
        }
        assert sdk.callback_handler(request) == "ask_research: first"
        current = "second"
        assert sdk.callback_handler(request) == "ask_research: second"
        reviewer = {**request, "session_id": note.id + "-review", "role": "note_review"}
        assert sdk.callback_handler(reviewer) == "note_review: second"
        with pytest.raises(PermissionError):
            sdk.callback_handler({**reviewer, "role": "ask_research"})
        with pytest.raises(PermissionError):
            sdk.callback_handler({**request, "role": "note_review"})
        with pytest.raises(KeyError):
            sdk.callback_handler(
                {**request, "session_id": note.id, "role": "note_writer"}
            )
    finally:
        runtime.stop()


@user_context("writer")
def test_student_source_tool_opt_in(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    utterances = ["First student message"]
    seen = {}

    def opted_in(context):
        seen["source"] = context["student_source"]()

    def ordinary(context):
        seen["ordinary"] = "student_source" in context

    try:
        agent.register_extension(
            "learning",
            AgentExtension(
                id="source",
                roles=("ask_research",),
                tools=(
                    AgentExtensionTool(
                        name="record",
                        description="Read student evidence.",
                        parameters={"type": "object"},
                        handler=opted_in,
                        needs_student_source=True,
                    ),
                    _custom_tool("lookup", handler=ordinary),
                ),
            ),
        )
        session = agent.create_session(
            "ask", role="ask_research", student_source=lambda: tuple(utterances)
        )
        declaration = sdk.sessions[session.id]
        assert "student_source" not in declaration["meta"]
        assert utterances[0] not in repr(declaration)
        request = {
            "session_id": session.id,
            "role": "ask_research",
            "kind": "tool",
            "name": "lookup",
            "arguments": {"parameters": {}, "workspace": {}},
        }
        sdk.callback_handler(request)
        utterances.append("Accepted student follow-up")
        sdk.callback_handler({**request, "name": "record"})
        assert seen == {"ordinary": False, "source": tuple(utterances)}
    finally:
        runtime.stop()


@user_context("writer")
def test_prompt_extensions_do_not_require_callbacks(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        agent.register_extension(
            "prompt",
            AgentExtension(id="context", roles=("default",), prompt="Use the source."),
        )
        session = agent.create_session("plain")
        assert sdk.sessions[session.id]["extensions"]["prompts"] == ["Use the source."]
        assert not hasattr(sdk, "set_callback_handler")
    finally:
        runtime.stop()


@user_context("writer")
def test_extensions_reject_tool_collisions(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        first = AgentExtension(id="first", roles=("default",), tools=(_custom_tool(),))
        agent.register_extension("one", first)
        with pytest.raises(ValueError):
            agent.register_extension("one", first)
        with pytest.raises(ValueError):
            agent.register_extension(
                "two",
                AgentExtension(
                    id="second", roles=("default",), tools=(_custom_tool(),)
                ),
            )
        for reserved in (
            "read",
            "grep",
            "glob",
            "edit",
            "write",
            "request_review",
            "spawn_subagent",
            "wait_subagent",
            "list_agents",
            "send_message",
        ):
            with pytest.raises(ValueError):
                agent.register_extension(
                    "reserved",
                    AgentExtension(
                        id=reserved,
                        roles=("default",),
                        tools=(_custom_tool(reserved),),
                    ),
                )
        agent.register_extension(
            "two",
            AgentExtension(
                id="other_role",
                roles=("ask_research",),
                tools=(_custom_tool(),),
            ),
        )
        with pytest.raises(RuntimeError):
            agent.create_session("requires_callbacks")
        assert not sdk.sessions
        with pytest.raises(ValueError):
            agent.create_session("undeclared", role="note_chunk", tools=["lookup"])
    finally:
        runtime.stop()


@user_context("writer")
def test_hook_order_and_reviewer_snapshot(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    seen = []

    def hook(name, priority=0):
        return AgentCompletionHook(
            name,
            lambda context: seen.append(context) or {"continue": name},
            priority=priority,
        )

    try:
        agent.register_extension(
            "z",
            AgentExtension(
                id="last",
                roles=("note_review",),
                prompt="Last prompt.",
                completion_hooks=(hook("a"),),
                priority=1,
            ),
        )
        agent.register_extension(
            "a",
            AgentExtension(
                id="z",
                roles=("note_review",),
                prompt="Second prompt.",
                completion_hooks=(hook("z"), hook("A")),
            ),
        )
        agent.register_extension(
            "a",
            AgentExtension(
                id="A",
                roles=("note_review",),
                prompt="First prompt.",
                completion_hooks=(hook("early", -1),),
                tools=(_custom_tool(),),
            ),
        )
        extra = tmp_path / "extra.md"
        extra.write_text("content")
        writer = agent.create_session(
            "writer",
            role="note_writer",
            class_id="review-class",
            files={"extra.md": extra},
            meta={
                "review": {
                    "role": "note_review",
                    "targets": ["extra.md"],
                    "sources": [],
                }
            },
        )
        payload = sdk.sessions[writer.id]["extensions"]
        assert payload["prompts"] == []
        reviewer = payload["reviewer"]
        assert "reviewer" not in reviewer
        assert reviewer["prompts"] == [
            "First prompt.",
            "Second prompt.",
            "Last prompt.",
        ]
        names = [
            f"{item['owner']}/{item['id']}" for item in reviewer["completion_hooks"]
        ]
        assert names == ["a/early", "a/A", "a/z", "z/a"]
        calls = [{"name": "read", "arguments": {}, "result": "content"}]
        for name in names:
            assert sdk.callback_handler(
                {
                    "session_id": writer.id + "-review",
                    "role": "note_review",
                    "kind": "completion_hook",
                    "name": name,
                    "arguments": {
                        "text": "report",
                        "workspace": {"extra.md": str(extra)},
                        "tool_calls": calls,
                    },
                }
            ) == {"continue": name.split("/")[1]}
        assert len(seen) == 4
        assert all(
            context
            == {
                "session_id": writer.id + "-review",
                "owner_session_id": writer.id,
                "class_id": "review-class",
                "role": "note_review",
                "workspace": {"extra.md": str(extra)},
                "text": "report",
                "tool_calls": calls,
                "review_targets": ("extra.md",),
            }
            for context in seen
        )
        assert (
            sdk.callback_handler(
                {
                    "session_id": writer.id + "-review",
                    "role": "note_review",
                    "kind": "tool",
                    "name": "lookup",
                    "arguments": {
                        "parameters": {},
                        "workspace": {"extra.md": str(extra)},
                    },
                }
            )["content"][0]["text"]
            == "value"
        )
    finally:
        runtime.stop()


@user_context("writer")
def test_unregister_preserves_live_callbacks(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    try:
        agent.register_extension(
            "owner",
            AgentExtension(id="tool", roles=("default",), tools=(_custom_tool(),)),
        )
        session = agent.create_session("live")
        agent.unregister_extensions("owner")
        fresh = agent.create_session("fresh")
        assert sdk.sessions[fresh.id]["extensions"]["tools"] == []
        request = {
            "session_id": session.id,
            "role": "default",
            "kind": "tool",
            "name": "lookup",
            "arguments": {"parameters": {}, "workspace": {}},
        }
        assert sdk.callback_handler(request)["content"][0]["text"] == "value"
        agent.close(session.id)
        with pytest.raises(KeyError):
            sdk.callback_handler(request)
    finally:
        runtime.stop()


@user_context("writer")
def test_plugin_unload_removes_extensions(tmp_path):
    class ExtensionPlugin(Plugin):
        id = "extension_owner"
        requires = ("agent",)

        def setup(self, ctx):
            ctx.require("agent").register_extension(
                self.id,
                AgentExtension(id="prompt", roles=("default",), prompt="Owner prompt."),
            )

    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        runtime.plugins.load_plugin(ExtensionPlugin())
        existing = agent.create_session("existing")
        runtime.plugins.unload("extension_owner")
        fresh = agent.create_session("fresh")
        assert sdk.sessions[existing.id]["extensions"]["prompts"] == ["Owner prompt."]
        assert sdk.sessions[fresh.id]["extensions"]["prompts"] == []
        assert agent.get_session(existing.id) is not None
    finally:
        runtime.stop()


@pytest.mark.parametrize("result", [{"continue": ""}, {"continue": "  "}, True])
@user_context("writer")
def test_hook_rejects_invalid_results(tmp_path, result):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    try:
        agent.register_extension(
            "owner",
            AgentExtension(
                id="hook",
                roles=("default",),
                completion_hooks=(
                    AgentCompletionHook("check", lambda context: result),
                ),
            ),
        )
        session = agent.create_session("hook")
        with pytest.raises(TypeError):
            sdk.callback_handler(
                {
                    "session_id": session.id,
                    "role": "default",
                    "kind": "completion_hook",
                    "name": "owner/check",
                    "arguments": {
                        "text": "malformed report",
                        "workspace": {},
                        "tool_calls": [],
                    },
                }
            )
    finally:
        runtime.stop()


@user_context("writer")
def test_hook_exceptions_propagate(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)

    def fail(context):
        raise RuntimeError("hook failure")

    try:
        agent.register_extension(
            "owner",
            AgentExtension(
                id="hook",
                roles=("default",),
                completion_hooks=(AgentCompletionHook("check", fail),),
            ),
        )
        session = agent.create_session("hook")
        with pytest.raises(RuntimeError):
            sdk.callback_handler(
                {
                    "session_id": session.id,
                    "role": "default",
                    "kind": "completion_hook",
                    "name": "owner/check",
                    "arguments": {
                        "text": "malformed report",
                        "workspace": {},
                        "tool_calls": [],
                    },
                }
            )
    finally:
        runtime.stop()


@user_context("writer")
def test_custom_roles_and_reviewer_callbacks(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path, runtime_type=CallbackRuntime)
    try:
        sdk.register_role("custom", "custom_writer", "Writer")
        sdk.register_role("custom", "custom_review", "Reviewer")
        for role in ("custom_writer", "custom_review"):
            agent.register_extension(
                "custom",
                AgentExtension(
                    id=role,
                    roles=(role,),
                    prompt=role,
                    tools=(_custom_tool(handler=lambda context: context["role"]),),
                ),
            )
        agent.register_agent(AgentProfile(name="custom", role="custom_writer"))
        session = agent.create_session(
            "custom",
            agent="custom",
            tools=["lookup"],
            meta={"review": {"role": "custom_review", "targets": [], "sources": []}},
        )
        assert session.role == "custom_writer"
        extensions = sdk.sessions[session.id]["extensions"]
        assert extensions["prompts"] == ["custom_writer"]
        assert extensions["reviewer"]["prompts"] == ["custom_review"]
        for suffix, role in (("", "custom_writer"), ("-review", "custom_review")):
            assert (
                sdk.callback_handler(
                    {
                        "session_id": session.id + suffix,
                        "role": role,
                        "kind": "tool",
                        "name": "lookup",
                        "arguments": {"parameters": {}, "workspace": {}},
                    }
                )
                == role
            )
    finally:
        runtime.stop()


@user_context("writer")
def test_unregistered_roles_are_rejected(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    try:
        with pytest.raises(ValueError):
            agent.register_extension(
                "custom", AgentExtension(id="missing", roles=("missing",))
            )
        with pytest.raises(ValueError):
            agent.create_session("missing", role="missing")
        with pytest.raises(ValueError):
            agent.create_session("review", meta={"review": {"role": "missing"}})
        assert not sdk.sessions
    finally:
        runtime.stop()
