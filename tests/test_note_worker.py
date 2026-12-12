from types import SimpleNamespace

import pytest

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
        self.prompts = []
        self.inputs = []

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


def _seed_draft_inputs(workspace: StepWorkspace) -> None:
    workspace.path("lecture_source.md").write_text("Lecture material", encoding="utf-8")
    workspace.path("outline.json").write_text('{"blocks": []}', encoding="utf-8")
    workspace.path("outline.md").write_text("# Outline\n", encoding="utf-8")


def test_writer_publishes_only_declared_notes(note_env, tmp_path):
    pipeline, _, agent, _ = note_env
    with StepWorkspace(tmp_path, "lecture", "note", "draft") as workspace:
        instruction = "Explain the proof"
        _seed_draft_inputs(workspace)
        ctx = StepContext(
            "lecture",
            "note",
            "draft",
            "draft",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        pipeline._step_draft(ctx, instruction)
        workspace.commit((*NOTE_HEADERS, "draft_knowledge.md"))
        (session,) = agent.sessions
        assert "lecture_source.md" in session.workspace.readonly
        assert (
            session.workspace.text("lecture_source.md")
            == workspace.path("lecture_source.md").read_text()
        )
        assert agent.prompts[0].startswith(instruction)
        generated = {name: workspace.path(name).read_bytes() for name in NOTE_HEADERS}
    for name in NOTE_HEADERS:
        assert (
            tmp_path / "users/default/classes/lecture/phases/note" / name
        ).read_bytes() == generated[name]
    assert not (tmp_path / "classes/lecture/phases/note/lecture_source.md").exists()
    assert agent.closed == [session.id]


def test_writer_failure_closes_session(note_env, tmp_path):
    pipeline, _, agent, settings = note_env
    agent.error = "Provider failed"
    settings.set("notes.review_enabled", True)
    with StepWorkspace(tmp_path, "lecture", "note", "draft") as workspace:
        _seed_draft_inputs(workspace)
        ctx = StepContext(
            "lecture",
            "note",
            "draft",
            "draft",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        with pytest.raises(RuntimeError):
            pipeline._step_draft(ctx, None)
    assert agent.closed == [agent.sessions[0].id]
    assert not pipeline._active


def test_header_only_notes_are_rejected(note_env, tmp_path):
    pipeline, _, agent, _ = note_env
    agent.body = ""
    with StepWorkspace(tmp_path, "lecture", "note", "draft") as workspace:
        _seed_draft_inputs(workspace)
        ctx = StepContext(
            "lecture",
            "note",
            "draft",
            "draft",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        with pytest.raises(RuntimeError):
            pipeline._step_draft(ctx, None)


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
    root.resolve("outline.json").write_text('{"blocks": []}')
    root.resolve("outline.md").write_text("# Outline\n")
    reads = tuple(
        FileSpec(phase="note", path=name)
        for name in (*NOTE_HEADERS, "lecture_source.md", "outline.json", "outline.md")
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
    with StepWorkspace(tmp_path, "lecture", "note", "draft", reads=reads) as workspace:
        pipeline._step_draft(
            StepContext(
                "lecture",
                "note",
                "draft",
                "draft",
                workspace,
                GroupChannel(),
                CancellationEvent(),
            ),
            "Revise the proof",
        )
    assert observed == previous
