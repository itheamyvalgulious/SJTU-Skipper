from types import SimpleNamespace
import json
import pytest
from plugins.notes import NotesService
from plugins.notes.view import NotesView
from plugins.notes.types import NotePublication


def test_service_uses_pipeline_files(tmp_path):
    expected = {"knowledge": tmp_path / "chunk_note_knowledge.md"}
    pipeline = SimpleNamespace(
        draft_paths=lambda sid: expected,
        note_files=lambda kind: {"knowledge": (f"{kind}.md", "知识")},
        running_tasks=lambda: [],
    )
    service = NotesService(pipeline, SimpleNamespace())
    assert service.draft_paths("course") == expected
    assert service.note_files(NotePublication.CHUNK)["knowledge"][0] == "chunk.md"


def test_service_opens_final_chunk_and_log_views():
    calls = []
    view = SimpleNamespace(
        open_notes=lambda sid, doc: calls.append(("final", sid, doc)),
        open_chunk_notes=lambda sid, doc: calls.append(("chunk", sid, doc)),
        open_logs=lambda sid: calls.append(("logs", sid)),
    )
    service = NotesService(SimpleNamespace(), view)
    service.open_notes("course", "knowledge")
    service.open_chunk_notes("course", "notice")
    service.open_logs("course")
    assert calls == [
        ("final", "course", "knowledge"),
        ("chunk", "course", "notice"),
        ("logs", "course"),
    ]


def test_toggle_retains_source_records():
    values = {}
    plugin = NotesView()
    plugin.settings = SimpleNamespace(
        set=lambda key, value: values.update({key: value})
    )
    plugin.ctx = SimpleNamespace(ui=SimpleNamespace(refresh=lambda event: None))
    assert plugin._chunk_toggle({"enabled": False})["ok"]
    assert values["notes.chunks_enabled"] is False


@pytest.mark.parametrize("selected", ["", "boot"])
def test_empty_selection_hides_notes(selected, navigation):
    plugin = NotesView()
    navigation.class_id = selected
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            current=SimpleNamespace(session_id="processing"),
        )
    )
    assert plugin._render_chunks() == []
    assert not plugin._chunk_read({})["ok"]


@pytest.mark.parametrize("target", ["", "boot"])
def test_invalid_read_target_does_not_use_selection(target, navigation):
    plugin = NotesView()
    navigation.class_id = "selected"
    plugin.ctx = SimpleNamespace()
    assert not plugin._chunk_read({"session_id": target})["ok"]


@pytest.mark.parametrize(
    "action, prefix, title, suffix",
    [
        ("_read", "note", "完整笔记", "notes"),
        ("_chunk_read", "chunk_note", "分段笔记", "chunk-notes"),
    ],
)
def test_notes_use_selected_or_explicit_class(
    tmp_path, navigation, action, prefix, title, suffix
):
    reads = []
    statuses = []
    reader = SimpleNamespace(show=lambda **kwargs: reads.append(kwargs) or "note-page")
    plugin = NotesView()
    navigation.class_id = "selected"
    navigation.class_meta = {"course_name": "线性代数", "label": "第一讲"}
    open_notes = getattr(plugin, action)
    plugin.ctx = SimpleNamespace(
        data_dir=tmp_path,
        streams=SimpleNamespace(
            get_session=lambda _sid: None,
        ),
        require=lambda name: reader,
    )
    plugin.settings = SimpleNamespace(get=lambda key, default: default)
    plugin.pipeline = SimpleNamespace(
        status=lambda sid: statuses.append(sid) or {"errors": [], "published_end": 12},
        note_files=lambda kind: {
            "knowledge": (f"{prefix}_knowledge.md", "知识"),
            "notice": (f"{prefix}_notice.md", "通知"),
        },
    )
    assert plugin._render_chunks()
    assert statuses == ["selected"]
    assert not open_notes({})["ok"]
    assert reads == []
    for sid in ("selected", "task-page"):
        root = tmp_path / "sessions" / sid
        (root / "notes").mkdir(parents=True)
        (root / "notes" / f"{prefix}_notice.md").write_text(
            "Published", encoding="utf-8"
        )
        (root / "meta.json").write_text(
            json.dumps({"meta": {"course_name": "数值分析", "class_label": "第二讲"}}),
            encoding="utf-8",
        )
    assert open_notes({})["ok"]
    assert open_notes({"session_id": "task-page"})["ok"]
    assert [read["page_key"] for read in reads] == [
        f"selected:{suffix}",
        f"task-page:{suffix}",
    ]
    assert [read["title"] for read in reads] == [
        f"{title} · 线性代数 第一讲",
        f"{title} · 数值分析 第二讲",
    ]
    assert [[doc["key"] for doc in read["docs"]] for read in reads] == [
        ["notice"],
        ["notice"],
    ]
