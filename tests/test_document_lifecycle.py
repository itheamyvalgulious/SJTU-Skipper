import json
from types import SimpleNamespace

import pytest

from core.context import user_context
from core.scheduler import FileSpec, PhaseWorkspace, Scope, StepWorkspace
from integrations.manim import web
from plugins.preference.store import Operation, Preference, PreferenceStore
from plugins.preference.store import Scope as PreferenceScope
from plugins.reader import ReaderPlugin
from plugins.semester import SemesterPlugin
from tests.support import plugin_context


@user_context("reader-user")
def test_reader_excludes_links_and_research_copies(tmp_path, monkeypatch):
    ctx = plugin_context(tmp_path, "reader")
    monkeypatch.setattr(type(ctx), "can", lambda self, key: True)
    plugin = ReaderPlugin()
    plugin.setup(ctx)
    reader = ctx.require("reader")
    note = PhaseWorkspace(tmp_path, "lecture", "note").resolve("note_knowledge.md")
    note.parent.mkdir(parents=True)
    note.write_text("abc")
    hidden = tmp_path / "other.md"
    hidden.write_text("def")
    note.with_name("note_notice.md").symlink_to(hidden)
    qa = PhaseWorkspace(tmp_path, "lecture", "ask").resolve("qa.json")
    qa.parent.mkdir()
    qa.symlink_to(hidden)
    with StepWorkspace(tmp_path, "lecture", "ask", "research") as research:
        research.path("note").mkdir()
        research.path("note/note_knowledge.md").write_text("abc")
        documents = reader.list_documents("lecture")
        assert documents["drafts"] == []
        assert [item["path"] for item in documents["published"]] == [note.name]
        assert (
            reader.get_content("lecture", "published", "note", note.name)["qa_items"]
            == []
        )
        with pytest.raises(ValueError):
            reader.get_content("lecture", "published", "note", "note_notice.md")


@user_context("review-user")
def test_recall_uses_staged_course_inputs(tmp_path):
    course = Scope(kind="course", id="course")
    selected = Scope(id="selected")
    raw = PhaseWorkspace(tmp_path, selected, "prepare").resolve("transcript.jsonl")
    raw.parent.mkdir(parents=True)
    raw.write_text(json.dumps({"start": 0, "end": 900, "text": "abc"}))
    other = PhaseWorkspace(tmp_path, "other", "prepare").resolve(raw.name)
    other.parent.mkdir(parents=True)
    other.write_bytes(raw.read_bytes())
    reads = (FileSpec(scope=selected, phase="prepare", path=raw.name),)
    with StepWorkspace(tmp_path, course, "semester", "write", reads) as workspace:
        ctx = SimpleNamespace(
            workspace=workspace, scope=course, user_id=workspace.user_id
        )
        raw.unlink()
        plugin = SemesterPlugin()
        plugin.ctx = plugin_context(tmp_path, "semester")
        window = plugin._load_expanded_raw_window
        assert window(ctx, "class:selected", 200, 220)
        assert not window(ctx, "class:selected", 1500, 1520)
        assert not window(ctx, "class:other", None, None)


def test_preference_removal_requires_delete(tmp_path):
    store = PreferenceStore(tmp_path / "prefs.db")
    try:
        original = Preference("abc", frozenset({PreferenceScope.ASK}))
        store.save(original)
        ((key, _),) = store.items()
        suggestion = store.propose(
            Operation.REMOVE, None, target=key, visible_scope=PreferenceScope.ASK
        )
        with pytest.raises(PermissionError):
            store.resolve(suggestion, accept=True, allow_delete=False)
        confirmed, pending = store.snapshot()
        assert confirmed == [(key, original)]
        assert [item.id for item in pending] == [suggestion]
        store.resolve(suggestion, accept=False, allow_delete=False)
        assert store.snapshot() == (confirmed, [])
    finally:
        store.close()


@user_context("video-user")
def test_manim_start_failure_releases_slot(tmp_path, monkeypatch):
    note = PhaseWorkspace(tmp_path, "lecture", "note").resolve("note_knowledge.md")
    note.parent.mkdir(parents=True)
    note.write_text("abc")
    service = web.ManimVideoService(tmp_path, None)

    def fail(**kwargs):
        raise OSError

    monkeypatch.setattr(web, "Thread", fail)
    with pytest.raises(OSError):
        service.start("class:lecture")
    assert service.list_lectures()["active"] is None
    service.close()
    with pytest.raises(RuntimeError):
        service.start("class:lecture")
