import json

from core.class_material import render
from core.context import user_context
from core.scheduler import (
    FileSpec,
    GroupChannel,
    PhaseWorkspace,
    StepContext,
    StepWorkspace,
)
from core.scheduler.models import CancellationEvent
from plugins.notes.prompts import NOTE_HEADERS


@user_context("student")
def test_chunk_publishes_separate_files_with_bounded_sources(
    note_env, tmp_path, monkeypatch
):
    pipeline, _, agent, _ = note_env
    rendered = []

    def capture(records):
        rendered.append(records)
        return render(records)

    monkeypatch.setattr("plugins.notes.pipeline.render", capture)
    records = [
        {"start": 0, "end": 1, "text": "Previous"},
        {"start": 60, "end": 61, "text": "Current"},
        {"start": 120, "end": 121, "text": "Future"},
    ]
    path = PhaseWorkspace(tmp_path, "lecture", "prepare").resolve("stt/chunk.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in records), encoding="utf-8"
    )
    reads = (FileSpec(phase="prepare", path="stt/chunk.jsonl"),)
    group = pipeline.chunk_group(1, 60, 120, 0, reads, ())
    (step,) = group.steps
    progress = []
    with StepWorkspace(
        tmp_path, "lecture", "prepare", step.id, reads=step.reads
    ) as workspace:
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "prepare",
            step.id,
            group.id,
            workspace,
            GroupChannel(),
            CancellationEvent(),
            progress_reporter=progress.append,
        )
        step.runner(ctx)
        assert progress == [
            {"completed": value, "total": 60, "unit": "seconds"} for value in (0, 60)
        ]
        (session,) = agent.sessions
        assert session.role == "note_chunk"
        assert [row["start"] for row in rendered[1]] == [60]
        assert [row["start"] for row in rendered[2]] == [0]
        generated = {
            name: workspace.path(f"chunks/0001/{name}").read_bytes()
            for name in NOTE_HEADERS
        }
        workspace.commit(step.writes)
    interval = json.loads(
        PhaseWorkspace(tmp_path, "lecture", "prepare")
        .resolve("chunks/0001/interval.json")
        .read_text()
    )
    assert interval == {"start": 60, "end": 120}
    for name in NOTE_HEADERS:
        assert (
            PhaseWorkspace(tmp_path, "lecture", "prepare")
            .resolve(f"chunks/0001/{name}")
            .read_bytes()
            == generated[name]
        )


@user_context("student")
def test_empty_chunk_does_not_call_agent(note_env, tmp_path):
    pipeline, _, agent, _ = note_env
    group = pipeline.chunk_group(0, 0, 60, 0, (), ())
    (step,) = group.steps
    progress = []
    with StepWorkspace(tmp_path, "lecture", "prepare", step.id) as workspace:
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "prepare",
            step.id,
            group.id,
            workspace,
            GroupChannel(),
            CancellationEvent(),
            progress_reporter=progress.append,
        )
        step.runner(ctx)
        assert progress[-1] == {"completed": 60, "total": 60, "unit": "seconds"}
        assert agent.sessions == []
        for name, header in NOTE_HEADERS.items():
            assert workspace.path(f"chunks/0000/{name}").read_text() == header


@user_context("student")
def test_crossing_transcript_is_context_not_duplicate_core(
    note_env, tmp_path, monkeypatch
):
    pipeline, _, _, _ = note_env
    rendered = []

    def capture(records):
        rendered.append(records)
        return render(records)

    monkeypatch.setattr("plugins.notes.pipeline.render", capture)
    path = PhaseWorkspace(tmp_path, "lecture", "prepare").resolve("stt/chunk.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"start": 55, "end": 65, "text": "Previous proof"},
                {"start": 60, "end": 70, "text": "New content"},
            ]
        )
        + "\n"
    )
    reads = (FileSpec(phase="prepare", path="stt/chunk.jsonl"),)
    group = pipeline.chunk_group(1, 60, 120, 0, reads, ())
    (step,) = group.steps
    with StepWorkspace(
        tmp_path, "lecture", "prepare", step.id, reads=reads
    ) as workspace:
        step.runner(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                step.id,
                group.id,
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
        )
    assert [row["start"] for row in rendered[0]] == [55, 60]
    assert [row["start"] for row in rendered[1]] == [60]
    assert [row["start"] for row in rendered[2]] == [55]


@user_context("student")
def test_recognition_gap_is_visible_in_note_source(note_env, tmp_path, monkeypatch):
    pipeline, _, _, _ = note_env
    rendered = []

    def capture(records):
        rendered.append(records)
        return render(records)

    monkeypatch.setattr("plugins.notes.pipeline.render", capture)
    path = PhaseWorkspace(tmp_path, "lecture", "prepare").resolve("visual.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"start": 0, "end": 10, "error": {"message": "Board recognition failed"}}
        )
        + "\n"
    )
    reads = (FileSpec(phase="prepare", path="visual.jsonl"),)
    group = pipeline.chunk_group(0, 0, 60, 0, reads, ())
    (step,) = group.steps
    with StepWorkspace(
        tmp_path, "lecture", "prepare", step.id, reads=reads
    ) as workspace:
        step.runner(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                step.id,
                group.id,
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
        )
    (gap,) = rendered[1]
    assert gap["start"] == 0
    assert gap["end"] == 10
    assert gap["text"] == gap["error"]["message"]
