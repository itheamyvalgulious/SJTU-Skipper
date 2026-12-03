import json

import pytest

from config import load_config
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from tests.support import FakeLLM
from tests.test_agent import StubLLMPlugin


@pytest.fixture
def notes_app(tmp_path):
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=FakeLLM(),
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
        ],
    )
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.stop()


def test_toggle_retains_source_and_published_chunks(tmp_path, navigation, notes_app):
    navigation.class_id = "lecture"
    root = tmp_path / "sessions" / "lecture"
    notes = root / "notes"
    notes.mkdir(parents=True)
    transcript = root / "transcript.jsonl"
    original = '{"start": 0, "end": 2, "text": "Original theorem"}\n'
    transcript.write_text(original)
    preview = notes / "chunk_note_knowledge.md"
    preview.write_text("# Draft\n\nTheorem with conditions.\n")
    service = notes_app.services.require("notes")
    assert service.status()["chunk_enabled"]

    assert notes_app.ui.dispatch_action("notes.chunk_toggle", {"enabled": False}).ok

    assert not service.status()["chunk_enabled"]
    assert transcript.read_text() == original
    assert service.draft_paths() == {"knowledge": preview}
    result = notes_app.ui.dispatch_action("notes.chunk_read")
    assert result.ok, result.message
    tabs = notes_app.ui.state()["page_content"][result.open_page][0]["tabs"]
    assert "Theorem with conditions." in tabs[0]["blocks"][0]["html"]


@pytest.mark.parametrize("selected", ["", "boot"])
def test_empty_selection_hides_notes(selected, navigation, notes_app):
    navigation.class_id = selected
    notes_app.hub.start_session("processing")
    tab = next(tab for tab in notes_app.ui.state()["right_tabs"] if tab["id"] == "note")
    item = next(item for item in tab["toolbox"] if item["id"] == "notes.chunks")
    assert item["blocks"] == []
    assert not notes_app.ui.dispatch_action("notes.chunk_read").ok


@pytest.mark.parametrize("target", ["", "boot"])
def test_invalid_read_target_does_not_use_selection(
    target, tmp_path, navigation, notes_app
):
    navigation.class_id = "selected"
    notes = tmp_path / "sessions" / "selected" / "notes"
    notes.mkdir(parents=True)
    (notes / "chunk_note_knowledge.md").write_text("# Selected draft\n")
    result = notes_app.ui.dispatch_action("notes.chunk_read", {"session_id": target})
    assert not result.ok and not result.open_page


@pytest.mark.parametrize(
    "action, prefix, title, suffix",
    [
        ("notes.read", "note", "完整笔记", "notes"),
        ("notes.chunk_read", "chunk_note", "分段笔记", "chunk-notes"),
    ],
)
def test_notes_use_selected_or_explicit_class(
    tmp_path, navigation, notes_app, action, prefix, title, suffix
):
    navigation.class_id = "selected"
    navigation.class_meta = {"course_name": "线性代数", "label": "第一讲"}
    missing = notes_app.ui.dispatch_action(action)
    assert not missing.ok and not missing.open_page
    for sid in ("selected", "task-page"):
        root = tmp_path / "sessions" / sid
        (root / "notes").mkdir(parents=True)
        (root / "notes" / f"{prefix}_notice.md").write_text(
            f"# Published\n\nContent for {sid}.\n", encoding="utf-8"
        )
        (root / "meta.json").write_text(
            json.dumps({"meta": {"course_name": "数值分析", "class_label": "第二讲"}}),
            encoding="utf-8",
        )
    for sid, metadata, payload in (
        ("selected", "线性代数 第一讲", {}),
        ("task-page", "数值分析 第二讲", {"session_id": "task-page"}),
    ):
        result = notes_app.ui.dispatch_action(action, payload)
        assert result.ok, result.message
        page = f"reader:notes:{sid}:{suffix}"
        assert result.open_page == page
        state = notes_app.ui.state()
        titles = {item["id"]: item["title"] for item in state["pages"]}
        assert titles[page] == f"{title} · {metadata}"
        (tab,) = state["page_content"][page][0]["tabs"]
        assert tab["meta"]["doc_key"] == "notice"
        assert f"Content for {sid}." in tab["blocks"][0]["html"]
