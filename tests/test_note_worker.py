from types import SimpleNamespace

import pytest

from core.context import user_context
from core.scheduler import GroupChannel, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.notes.prompts import NOTE_HEADERS


class WritingAgent:
    def __init__(self, *, error=None, review_passed=True, body="Body"):
        self.sessions = []
        self.closed = []
        self.error = error
        self.review_passed = review_passed
        self.body = body

        self.inputs = []
        self.prompts = []
        self.extensions = {}

    def register_extension(self, owner, extension):
        self.extensions[extension.id] = extension

    def unregister_extensions(self, owner):
        self.extensions.clear()

    def create_session(self, **kwargs):
        session = SimpleNamespace(id=f"writer-{len(self.sessions)}", **kwargs)
        self.sessions.append(session)
        return session

    def run(self, session_id, prompt, on_event=None):
        self.prompts.append(prompt)
        session = next(s for s in self.sessions if s.id == session_id)
        self.inputs.append(
            {name: session.workspace.text(name) for name in session.workspace.readonly}
        )
        for name in NOTE_HEADERS:
            session.workspace.write(name, f"# {name}\n{self.body}\n")
        return SimpleNamespace(error=self.error, review_passed=self.review_passed)

    def close(self, session_id):
        self.closed.append(session_id)

    def cancel(self, session_id):
        pass


@pytest.mark.parametrize(
    "pool,maximum,expected",
    [(1, 7, 1), (4, 7, 4), (12, 7, 8), (8, 0, 1), (8, 2, 3), (8, -1, 1)],
)
@user_context("student")
def test_writer_quota(note_env, tmp_path, pool, maximum, expected):
    pipeline, ctx, agent, settings = note_env
    settings.set("notes.max_subagents", maximum)
    review = maximum in (0, 2)
    settings.set("notes.review_enabled", review)
    groups, _ = pipeline._plan("lecture")
    writer = groups[-1].steps[0]
    with StepWorkspace(tmp_path, "lecture", "note", "write") as workspace:
        workspace.path("lecture_source.md").write_text("Source")
        step = StepContext(
            workspace.user_id,
            workspace.scope,
            "note",
            "write",
            "write",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        assert writer.quota_fn(step) == {"llm": 1}
        ctx.scheduler.register_pool("test", "llm", "LLM", default_limit=pool)
        step.quota = writer.quota_fn(step)
        assert step.quota == {"llm": expected}
        chunk = pipeline.chunk_group(0, 0, 60, 0, (), ()).steps[0]
        live = pipeline.live_step(
            {"class_id": "lecture", "user_id": workspace.user_id}, None, None
        )
        assert chunk.quota_fn(step) == live.quota_fn(step) == {"llm": 1}
        ctx.scheduler.set_pool_limit("llm", 2)
        settings.set("notes.max_subagents", 1)
        assert writer.quota_fn(step) == {"llm": 2}
        writer.runner(step)
        (session,) = agent.sessions
        if expected > 1:
            assistant = session.meta["assistant"]
            assert assistant["role"] == "note_assistant"
            assert assistant["limit"] == expected - 1
        else:
            assert "assistant" not in session.meta
        assert ("review" in session.meta) == review


@user_context("student")
def test_writer_publishes_only_declared_notes(note_env, tmp_path):
    pipeline, _, agent, _ = note_env
    with StepWorkspace(tmp_path, "lecture", "note", "write") as workspace:
        instruction = "Explain the proof"
        workspace.path("lecture_source.md").write_text(
            "Lecture material", encoding="utf-8"
        )
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "note",
            "write",
            "write",
            workspace,
            GroupChannel(),
            CancellationEvent(),
            quota={"llm": 1},
        )
        pipeline._final(ctx, instruction)
        workspace.commit(tuple(NOTE_HEADERS))
        (session,) = agent.sessions
        assert "lecture_source.md" in session.workspace.readonly
        assert (
            session.workspace.text("lecture_source.md")
            == workspace.path("lecture_source.md").read_text()
        )
        assert session.role == "note_writer"
        generated = {name: workspace.path(name).read_bytes() for name in NOTE_HEADERS}
    for name in NOTE_HEADERS:
        assert (
            tmp_path / "users/student/classes/lecture/phases/note" / name
        ).read_bytes() == generated[name]
    assert not (
        tmp_path / "users/student/classes/lecture/phases/note/lecture_source.md"
    ).exists()
    assert agent.closed == [session.id]


@pytest.mark.parametrize(
    "error,passed",
    [("Provider failed", True), (None, False)],
)
@user_context("student")
def test_writer_failure_closes_session(note_env, tmp_path, error, passed):
    pipeline, _, agent, settings = note_env
    agent.error, agent.review_passed = error, passed
    settings.set("notes.review_enabled", True)
    with StepWorkspace(tmp_path, "lecture", "note", "write") as workspace:
        workspace.path("lecture_source.md").write_text("Source", encoding="utf-8")
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "note",
            "write",
            "write",
            workspace,
            GroupChannel(),
            CancellationEvent(),
            quota={"llm": 1},
        )
        with pytest.raises(RuntimeError):
            pipeline._final(ctx, None)
    root = tmp_path / "users/student/classes/lecture/phases/note"
    assert not (root / "note_knowledge.md").exists()
    saved = root / ".drafts/write/note_knowledge.md"
    assert "Body" in saved.read_text()
    with StepWorkspace(tmp_path, "lecture", "note", "write") as retry:
        retry.persist_draft(tuple(NOTE_HEADERS))
        assert "Body" in retry.path("note_knowledge.md").read_text()
        retry.commit(tuple(NOTE_HEADERS))
    assert not saved.exists()
    assert "Body" in (root / "note_knowledge.md").read_text()
    assert agent.closed == [agent.sessions[0].id]
    assert not pipeline._active


@user_context("student")
def test_header_only_notes_are_rejected(note_env, tmp_path):
    pipeline, _, agent, _ = note_env
    agent.body = ""
    with StepWorkspace(tmp_path, "lecture", "note", "write") as workspace:
        workspace.path("lecture_source.md").write_text("Source", encoding="utf-8")
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "note",
            "write",
            "write",
            workspace,
            GroupChannel(),
            CancellationEvent(),
            quota={"llm": 1},
        )
        with pytest.raises(RuntimeError):
            pipeline._final(ctx, None)


@user_context("student")
def test_revision_agent_receives_previous_published_notes(
    note_env, tmp_path, monkeypatch
):
    from core.scheduler import FileSpec, PhaseWorkspace

    pipeline, _, agent, _ = note_env
    root = PhaseWorkspace(tmp_path, "lecture", "note")
    for name in NOTE_HEADERS:
        path = root.resolve(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# Existing\nPrevious body for {name}\n")
    previous = {name: root.resolve(name).read_text() for name in NOTE_HEADERS}
    root.resolve("lecture_source.md").write_text("Lecture source")
    reads = tuple(
        FileSpec(phase="note", path=name)
        for name in (*NOTE_HEADERS, "lecture_source.md")
    )
    observed = {}
    original_run = agent.run

    def run(session_id, prompt, on_event=None):
        session = next(
            session for session in agent.sessions if session.id == session_id
        )
        observed.update({name: session.workspace.text(name) for name in NOTE_HEADERS})
        return original_run(session_id, prompt, on_event)

    monkeypatch.setattr(agent, "run", run)
    with StepWorkspace(tmp_path, "lecture", "note", "write", reads=reads) as workspace:
        pipeline._final(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "note",
                "write",
                "write",
                workspace,
                GroupChannel(),
                CancellationEvent(),
                quota={"llm": 1},
            ),
            "Revise the proof",
        )
    assert observed == previous
