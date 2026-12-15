from types import SimpleNamespace

import pytest

from core import video_frames
from core.agent_types import AgentEvent, AgentEventType
from core.context import user_context
from core.scheduler import GroupChannel, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.notes import diagrams
from plugins.notes.prompts import NOTE_HEADERS


@user_context("student")
def test_preview_lifetime(note_env, tmp_path, monkeypatch):
    pipeline, ctx, agent, _ = note_env
    recording = tmp_path / "demo.mp4"
    ctx.services.register(
        "input",
        SimpleNamespace(recording_path=lambda key, number: tmp_path / f"{key}.mp4"),
    )

    def decode(path, timestamp):
        assert path == recording
        return timestamp + 1, b"frame"

    monkeypatch.setattr(video_frames, "nearest_frame", decode)
    compiled = []

    def compile_source(source, *, cancelled):
        compiled.append(source)
        if source == b"bad":
            raise ValueError
        return b"svg:" + source

    monkeypatch.setattr(diagrams, "render_graph", compile_source)
    monkeypatch.setattr(diagrams, "preview_png", lambda svg, **_: b"png:" + svg)
    run = agent.run
    assert set(agent.extensions["frames"].roles) == {"note_writer", "note_assistant"}
    assert set(agent.extensions["diagrams"].roles) == {
        "note_writer",
        "note_assistant",
        "note_review",
    }
    handler = agent.extensions["diagrams"].tools[0].handler
    logical = "tikz-graphs/points.tex"
    snapshot = tmp_path / "snapshot.tex"
    groups, _ = pipeline._plan("demo")
    step = groups[-1].steps[0]
    published = tmp_path / "users/student/classes/demo/phases/note"
    published.mkdir(parents=True)
    (published / "lecture_source.md").write_text("x")

    def change(session_id, prompt, on_event):
        workspace = agent.sessions[-1].workspace
        source = workspace.path(logical)
        svg = source.with_suffix(".svg")

        def notify():
            on_event(
                AgentEvent(AgentEventType.FILE, session_id, data={"file": logical})
            )

        def preview(role):
            return handler(
                {
                    "role": role,
                    "owner_session_id": session_id,
                    "workspace": {logical: str(snapshot)},
                    "parameters": {"name": "points"},
                }
            )

        frame = (
            agent.extensions["frames"]
            .tools[0]
            .handler(
                {
                    "role": "note_assistant",
                    "owner_session_id": session_id,
                    "class_id": "demo",
                    "parameters": {"video_number": 1, "timestamp_ms": 42},
                }
            )
        )
        assert frame["details"] == {"video_number": 1, "timestamp_ms": 43}
        snapshot.write_bytes(b"one")
        assert preview("note_assistant")["details"]["ok"]
        assert not svg.exists()
        workspace.write(logical, "one")
        notify()
        assert svg.read_bytes() == b"svg:one"
        (image,) = preview("note_review")["content"]
        assert image["type"] == "image"
        assert compiled == [b"one"]
        workspace.write(logical, "two")
        notify()
        assert not svg.exists()
        assert preview("note_review")["details"]["ok"]
        assert not svg.exists()
        snapshot.write_bytes(b"two")
        assert preview("note_writer")["details"]["ok"]
        assert svg.read_bytes() == b"svg:two"
        source.unlink()
        notify()
        assert not svg.exists()
        workspace.write(logical, "bad")
        snapshot.write_bytes(b"bad")
        failure = preview("note_review")
        assert failure["isError"] and failure["details"] == {
            "ok": False,
            "file": logical,
        }
        (source.parent / "extra.tex").write_bytes(b"extra")
        (source.parent / "nested").mkdir()
        (source.parent / "nested/error.tex").write_bytes(b"nested")
        (source.parent.parent / "outside.tex").write_bytes(b"outside")
        return run(session_id, prompt, on_event)

    monkeypatch.setattr(agent, "run", change)
    with StepWorkspace(
        tmp_path, "demo", "note", "write", reads=step.reads
    ) as workspace:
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
                quota={"llm": 2},
            ),
            None,
        )
        workspace.commit(step.writes)
    assert not pipeline._diagrams
    assert all((published / name).is_file() for name in NOTE_HEADERS)
    assert {p.name for p in (published / "tikz-graphs").iterdir()} == {
        "points.tex",
        "extra.tex",
        "extra.svg",
    }
    assert (published / logical).read_bytes() == b"bad"
    assert b"nested" not in compiled and b"outside" not in compiled
    with StepWorkspace(
        tmp_path, "demo", "note", "write", reads=step.reads
    ) as workspace:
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
        assert (state.root / "extra.tex").read_bytes() == b"extra"
        assert not (state.root / "extra.svg").exists()
        state.close()
        with pytest.raises(ValueError):
            state.preview(state.root / "extra.tex", b"extra", True)
    assert (published / "tikz-graphs/extra.svg").read_bytes() == b"svg:extra"
