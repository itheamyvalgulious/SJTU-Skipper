from types import SimpleNamespace
import logging
import threading
import pytest
from core.ui import UIManager
from integrations.sjtu_canvas import InputError
from plugins.notes.types import NotePhase
from plugins.notes.view import NotesView


@pytest.mark.parametrize("mode", ["direct", "skip"])
def test_stop_policy_is_session_bound(mode):
    calls = []
    plugin = NotesView()
    plugin.pipeline = SimpleNamespace(finalize=calls.append)
    plugin.settings = SimpleNamespace(get=lambda key, default: mode)
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            current=SimpleNamespace(session_id="current-course"),
            get_session=lambda sid: SimpleNamespace(meta={}),
        )
    )
    plugin._stopped({"session_id": "ended-course"})
    assert calls == (["ended-course"] if mode == "direct" else [])


def test_stale_stop_does_not_finalize_replacement():
    calls = []
    plugin = NotesView()
    plugin.pipeline = SimpleNamespace(finalize=calls.append)
    plugin.settings = SimpleNamespace(get=lambda key, default: "direct")
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            get_session=lambda sid: SimpleNamespace(started_at=2, meta={})
        )
    )
    plugin._stopped({"session_id": "course", "started_at": 1, "meta": {}})
    assert calls == []


def test_log_pages_keep_their_session(navigation):
    from tests.support import FakeSettings

    ui = UIManager()
    streams = SimpleNamespace(
        get_session=lambda sid: SimpleNamespace(
            meta={"course_name": "概率论", "class_label": sid}
        )
    )
    navigation.class_id = "first"
    states = {
        sid: {
            "session_id": sid,
            "generation_state": "finished",
            "phase": NotePhase.PUBLISHED,
            "has_publication": True,
            "published_end": 12,
            "tasks": [{"agents": {"main": {"role": "main", "label": sid}}}],
            "error": "generation failed" if sid == "first" else "",
            "errors": [{"error": "source failed"}, {"error": "source failed"}]
            if sid == "first"
            else [],
        }
        for sid in ("first", "second")
    }
    services = {
        "settings": FakeSettings(),
        "notes": SimpleNamespace(status=states.__getitem__),
    }
    plugin = NotesView()
    plugin.setup(
        SimpleNamespace(
            streams=streams,
            ui=ui,
            require=services.__getitem__,
            register_service=lambda *args: None,
            events=SimpleNamespace(on=lambda *args, **kwargs: None),
        ),
        services["notes"],
    )
    try:
        result = ui.dispatch_action("notes.logs", {})
        first_page = result.open_page
        ui.open_page(first_page)
        navigation.class_id = "second"
        second_page = ui.dispatch_action("notes.logs", {}).open_page
        ui.open_page(second_page)
        assert second_page != first_page
        states["first"]["tasks"][0]["agents"]["main"]["label"] = "updated first"
        ui.open_page(first_page)
        first = ui.state()["page_content"][first_page]
        assert first[0]["agents"][0]["label"] == "updated first"
        assert all(block["type"] == "agent_activity" for block in first)
        ui.open_page(second_page)
        assert (
            ui.state()["page_content"][second_page][0]["agents"][0]["label"] == "second"
        )
        titles = {page["id"]: page["title"] for page in ui.state()["pages"]}
        assert titles[first_page] == "Agent 日志 · 概率论 first"
        assert titles[second_page] == "Agent 日志 · 概率论 second"
        assert ui.dispatch_action("notes.logs", {}).open_page == second_page
    finally:
        plugin.teardown()
    assert not ui.has_page(first_page) and not ui.has_page(second_page)


@pytest.mark.parametrize("selected", ["", "boot"])
def test_empty_selection_hides_notes(selected, navigation):
    plugin = NotesView()
    navigation.class_id = selected
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            current=SimpleNamespace(session_id="processing"),
        )
    )
    assert plugin._render() == []
    for action in (
        "_generate",
        "_update",
        "_stop",
        "_delete",
        "_read",
        "_logs",
        "_fill_again",
    ):
        assert not getattr(plugin, action)({})["ok"]


@pytest.mark.parametrize("target", ["", "boot", "../unknown"])
def test_invalid_action_target_does_not_use_selection(target, navigation):
    plugin = NotesView()
    navigation.class_id = "selected"
    plugin.ctx = SimpleNamespace()
    for action in (
        "_generate",
        "_update",
        "_stop",
        "_delete",
        "_read",
        "_logs",
        "_fill_again",
    ):
        assert not getattr(plugin, action)({"session_id": target})["ok"]


@pytest.mark.parametrize(
    "phase, label", [(NotePhase.FAILED, "失败"), (NotePhase.CANCELLED, "已取消")]
)
def test_sidebar_offers_supplement_after_failure(phase, label, tmp_path, navigation):
    plugin = NotesView()
    navigation.class_id = "lecture"
    plugin.ctx = SimpleNamespace(data_dir=tmp_path)
    plugin.settings = SimpleNamespace(get=lambda _key, default: default)
    plugin.pipeline = SimpleNamespace(
        status=lambda _sid: {
            "generation_state": "finished",
            "phase": phase,
            "failed_chunks": 0,
        },
        note_files=lambda _publication: {},
    )
    html = plugin._render()[0]["html"]
    assert f'role="status">{label}<' in html
    assert 'data-action="notes.generate">补充笔记</button>' in html
    assert "input.complete" not in html


@pytest.mark.parametrize(
    "phase, can_update",
    [
        (NotePhase.PUBLISHED, False),
        (NotePhase.PUBLISHED, True),
        (NotePhase.FAILED, True),
    ],
)
def test_sidebar_offers_update_only_for_changed_published_source(
    phase, can_update, tmp_path, navigation
):
    from tests.support import FakeSettings

    ui = UIManager()
    calls = []
    plugin = NotesView()
    pipeline = SimpleNamespace(
        status=lambda _sid: {
            "generation_state": "finished",
            "phase": phase,
            "failed_chunks": 0,
            "has_publication": True,
            "can_update": can_update,
        },
        update=lambda sid: calls.append(sid) or can_update,
        note_files=lambda _publication: {},
    )
    plugin.setup(
        SimpleNamespace(
            data_dir=tmp_path,
            ui=ui,
            require=lambda _name: FakeSettings(),
            events=SimpleNamespace(on=lambda *args, **kwargs: None),
        ),
        pipeline,
    )
    try:
        navigation.class_id = "selected"
        html = plugin._render()[0]["html"]
        assert (
            'data-action="notes.update">更新完整笔记</button>' in html
        ) == can_update
        assert 'data-action="notes.generate"' not in html
        assert (
            ui.dispatch_action("notes.update", {"session_id": "target"}).ok
            == can_update
        )
        assert calls == ["target"]
    finally:
        plugin.teardown()


@pytest.mark.parametrize(
    ("outcome", "notice"),
    [
        (False, "未取得录播．"),
        (InputError("输入源正在使用，未开始补录．"), "输入源正在使用，未开始补录．"),
        (OSError("Unavailable"), "录播查询失败．"),
        (True, ""),
    ],
)
def test_fill_checks_once(outcome, notice, navigation):
    plugin = NotesView()
    navigation.class_id = "lecture"
    checked = []
    finalized = []
    plugin.pipeline = SimpleNamespace(
        finalize=lambda sid: finalized.append(sid) or True,
    )
    plugin.ctx = SimpleNamespace(logger=logging.getLogger(__name__))

    def look_up(sid):
        checked.append(sid)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    plugin.gap_filler = look_up
    plugin.notices[navigation.class_id] = "正在查询录播．"
    plugin._query_recording(navigation.class_id)
    assert checked == ["lecture"]
    assert finalized == (["lecture"] if notice else [])
    assert plugin.notices.get("lecture", "") == (
        f"{notice}笔记将使用已有来源．" if notice else ""
    )


def test_fill_does_not_start_twice(navigation):
    plugin = NotesView()
    navigation.class_id = "lecture"
    arrived, release = threading.Event(), threading.Event()
    plugin.ctx = SimpleNamespace(ui=UIManager())

    def look_up(sid):
        assert sid == "lecture"
        arrived.set()
        return release.wait(3)

    plugin.gap_filler = look_up
    assert plugin._fill_again({})["ok"]
    with plugin.fill_lock:
        thread = plugin.fill_threads["lecture"]
    try:
        assert arrived.wait(3)
        assert not plugin._fill_again({})["ok"]
    finally:
        release.set()
        thread.join(3)
    assert "lecture" not in plugin.notices
