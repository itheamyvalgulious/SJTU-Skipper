from __future__ import annotations

import json

import pytest

from core.context import user_context
from core.scheduler import (
    CancellationEvent,
    GroupChannel,
    PhaseWorkspace,
    StepContext,
    StepWorkspace,
)
from plugins.notes.prompts import NOTE_HEADERS


def publish(tmp_path, name, text, phase="note"):
    path = PhaseWorkspace(tmp_path, "lecture", phase).resolve(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@user_context("student")
def test_saved_draft_survives_cleanup_until_publication(tmp_path, reader):
    name = "note_knowledge.md"
    previous = publish(tmp_path, name, "Approved")
    with StepWorkspace(tmp_path, "lecture", "note", "write") as draft:
        draft.persist_draft((name, "tikz-graphs"))
        draft.path(name).write_text("Work in progress")
        draft.path("tikz-graphs").mkdir()
        draft.path("tikz-graphs/test.svg").write_text("<svg/>")
        assert len(reader.list_documents("lecture")["drafts"]) == 1
    documents = reader.list_documents("lecture")
    assert previous.read_text() == "Approved"
    assert [doc["path"] for doc in documents["published"]] == [name]
    (item,) = documents["drafts"]
    content = reader.get_content("lecture", "draft", "note", item["path"], step_id="write")
    assert content["readonly"] and content["markdown"] == "Work in progress"
    assert "tikz-graphs/test.svg" in content["graph_versions"]
    with StepWorkspace(tmp_path, "lecture", "note", "write") as retry:
        retry.persist_draft((name, "tikz-graphs"))
        assert retry.path(name).read_text() == "Work in progress"
        retry.path(name).write_text("Revised")
        retry.commit(("tikz-graphs", name))
    assert previous.read_text() == "Revised"
    assert reader.list_documents("lecture")["drafts"] == []


@user_context("student")
def test_reader_lists_published_chunks_and_temporary_drafts(tmp_path, reader):
    publish(tmp_path, "note_knowledge.md", "# Knowledge\nPublished")
    publish(tmp_path, "chunks/0000/note_knowledge.md", "Chunk")
    publish(tmp_path, "source.md", "Not a note")
    with StepWorkspace(tmp_path, "lecture", "note", "write") as draft:
        draft.path("note_knowledge.md").write_text("Draft", encoding="utf-8")
        documents = reader.list_documents("lecture")
        assert [item["path"] for item in documents["published"]] == [
            "note_knowledge.md"
        ]
        assert [item["path"] for item in documents["chunks"]] == [
            "chunks/0000/note_knowledge.md"
        ]
        (item,) = documents["drafts"]
        content = reader.get_content(
            "lecture", "draft", "note", item["path"], step_id=item["step_id"]
        )
        assert content["markdown"] == draft.path("note_knowledge.md").read_text()
        assert content["readonly"] is True
    assert reader.list_documents("lecture")["drafts"] == []
    with pytest.raises(ValueError):
        reader.get_content(
            "lecture", "draft", "note", item["path"], step_id=item["step_id"]
        )


@pytest.mark.parametrize(
    "transcript,status,reason",
    [
        (None, None, "no_transcript"),
        ('{"text":"  "}\n{"text":', "{", "no_transcript"),
        ("", '{"visual_only":true,"reason":"stt_disabled"}', "stt_disabled"),
        ('{"text":"x"}', '{"visual_only":true,"reason":"no_speech"}', ""),
    ],
)
@user_context("student")
def test_visual_mode_follows_prepare_material(
    tmp_path, reader, note_env, monkeypatch, transcript, status, reason
):
    pipeline, _, agent, settings = note_env
    settings.set("notes.review_enabled", True)
    publish(tmp_path, "visual.jsonl", '{"error":{"message":"gap"}}\n', "prepare")
    if transcript is not None:
        publish(tmp_path, "transcript.jsonl", transcript, "prepare")
    if status is not None:
        publish(tmp_path, "stream_status.json", status, "prepare")

    modes = []

    def capture(prompt, visual_only):
        modes.append(visual_only)
        return prompt

    monkeypatch.setattr("plugins.notes.pipeline.adapt_prompt_for_visual_only", capture)
    groups, _ = pipeline._plan("lecture")
    for group in groups:
        (step,) = group.steps
        with StepWorkspace(
            tmp_path, "lecture", "note", step.id, reads=step.reads
        ) as workspace:
            step.runner(
                StepContext(
                    workspace.user_id,
                    workspace.scope,
                    "note",
                    step.id,
                    group.id,
                    workspace,
                    GroupChannel(),
                    CancellationEvent(),
                    quota={"llm": 2},
                )
            )
            workspace.commit(step.writes)
    assert modes == [bool(reason)] * 3
    assert set(agent.inputs[0]) == {"lecture_source.md", "index.md"}
    published = PhaseWorkspace(tmp_path, "lecture", "note").list_files()
    assert set(published) == {"lecture_source.md", *NOTE_HEADERS}
    docs = reader.list_documents("lecture")
    assert docs["visual_only"] is bool(reason)
    assert docs["visual_only_reason"] == reason


@user_context("student")
def test_reader_ignores_incomplete_visual_records(tmp_path, reader):
    publish(tmp_path, "visual.jsonl", '{}\n{"text":" "}\n{"text":', "prepare")
    docs = reader.list_documents("lecture")
    assert docs["visual_only"] is False
    assert docs["visual_only_reason"] == ""


@user_context("student")
def test_reader_preserves_markdown_and_footnotes(tmp_path, reader):
    text = (
        "# Heading\n\n" + "Paragraph.\n" * 1000 + "Footnote[^a]\n\n[^a]: Definition\n"
    )
    publish(tmp_path, "note_knowledge.md", text)
    content = reader.get_content("lecture", "published", "note", "note_knowledge.md")
    assert content["markdown"] == text
    assert content["qa_items"] == []


@pytest.mark.parametrize(
    "path", ["missing.md", "../other/note_knowledge.md", "/etc/passwd"]
)
@user_context("student")
def test_reader_rejects_unknown_document(tmp_path, reader, path):
    publish(tmp_path, "note_knowledge.md", "Text")
    with pytest.raises(ValueError):
        reader.get_content("lecture", "published", "note", path)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (20, 40, [(1, 20, 40)]),
        (50, 80, [(1, 50, 60), (2, 0, 20)]),
        (60, 80, [(2, 0, 20)]),
        (110, 120, [(2, 50, 60)]),
    ],
)
@user_context("student")
def test_chunk_video_ranges(tmp_path, reader, start, end, expected):
    reader._plugin.ctx.scheduler.create_phase(
        "lecture",
        "prepare",
        [],
        meta={"parts": [{"start": 0, "end": 60}, {"start": 60, "end": 120}]},
    )
    path = publish(tmp_path, "chunks/0000/note_knowledge.md", "Chunk", "prepare")
    (path.parent / "interval.json").write_text(json.dumps({"start": start, "end": end}))
    with StepWorkspace(tmp_path, "lecture", "prepare", "live_notes") as draft:
        target = draft.path("chunks/0000/note_knowledge.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("Chunk")
        documents = reader.list_documents("lecture")
        assert documents["drafts"] == []
        (item,) = documents["chunks"]
        assert [
            (row["video_number"], row["start"], row["end"])
            for row in item["video_ranges"]
        ] == expected
