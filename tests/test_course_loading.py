from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.runtime import build_runtime
from integrations.sjtu_canvas import InputError, SJTUCatalog
from plugins.input import InputPlugin
from plugins.input.catalog import Catalog
from plugins.input.plugin import _INPUT_SETTINGS
from plugins.prepare.plugin import PreparePlugin, PrepareService
from plugins.settings import SettingsPlugin
from tests.support import FakeSettings, seed_authenticated_client


@pytest.fixture
def course_api(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("CANVAS_TOKEN", raising=False)
    state = SimpleNamespace(
        calls=[],
        courses=[{"id": "42", "name": "Calculus"}, {"id": "99", "name": "Physics"}],
        recordings={
            cid: [
                {
                    "video_id": f"video-{cid}",
                    "begin": "2024-01-01 08:00:00",
                    "end": "2024-01-01 08:45:00",
                }
            ]
            for cid in ("42", "99")
        },
        lives=[
            {
                "id": f"live-{cid}",
                "name": name,
                "begin": "2024-01-02 10:00:00",
                "end": "2024-01-02 10:45:00",
            }
            for cid, name in (("42", "Calculus"), ("99", "Physics"))
        ],
        directory_error=None,
        recording_error=None,
        live_error=None,
    )

    def courses(self):
        state.calls.append(("courses",))
        if state.directory_error:
            raise InputError(state.directory_error)
        return state.courses

    def recordings(self, course_id):
        state.calls.append(("recordings", course_id))
        if state.recording_error:
            raise InputError(state.recording_error)
        return state.recordings[course_id]

    def lives(self, start, end):
        state.calls.append(("lives",))
        if state.live_error:
            raise InputError(state.live_error)
        return state.lives

    def reject_video_auth(self, course_id):
        pytest.fail("Directory loading must not authorize a video client")

    monkeypatch.setattr(Catalog, "list_courses", courses)
    monkeypatch.setattr(Catalog, "list_recordings", recordings)
    monkeypatch.setattr(Catalog, "list_lives", lives)
    monkeypatch.setattr(SJTUCatalog, "_video_client_for", reject_video_auth)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), InputPlugin(), PreparePlugin()],
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(
            runtime, client, user_id="u-course", canvas_token="test-token"
        )
        state.client = client
        state.runtime = runtime
        yield state


def _expand(api, course_id="42"):
    response = api.client.get(f"/api/input/courses/{course_id}/classes")
    assert response.status_code == 200
    return response.json()


def test_directory_does_not_fetch_authorization_recordings_or_lives(course_api):
    api = course_api
    initial = api.client.get("/api/input/tree")
    assert initial.status_code == 200
    assert [
        (node["id"], node["course_id"], node["loaded"], node["children"])
        for node in initial.json()["tree"]
    ] == [
        ("course:42", "42", False, []),
        ("course:99", "99", False, []),
    ]
    assert api.client.get("/api/input/tree").json() == initial.json()
    refreshed = api.client.post("/api/input/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json() == initial.json()
    assert api.calls == [("courses",), ("courses",)]


def test_expansion_loads_only_selected_course_and_relevant_lives(course_api, tmp_path):
    api = course_api
    saved = tmp_path / "users" / "u-course" / "classes" / "saved" / "meta.json"
    saved.parent.mkdir(parents=True)
    saved.write_text(
        json.dumps(
            {
                "class_id": "saved",
                "title": "Saved lesson",
                "course_name": "Saved course",
            }
        )
    )
    response = _expand(api)
    assert response["errors"] == []
    assert [node["id"] for node in response["tree"]] == ["course:42"]
    node = response["tree"][0]
    assert node["course_id"] == "42"
    assert node["loaded"] is True
    assert {child["action"]["value"]["kind"] for child in node["children"]} == {
        "live",
        "recording",
    }
    assert all(child["action"]["value"]["course"] == "42" for child in node["children"])
    assert all(item.get("course_id") != "99" for item in response["classes"])
    assert any(item["class_id"] == "saved" for item in response["classes"])
    assert all("course_name" not in item for item in response["classes"])
    assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]
    directory = api.client.get("/api/input/tree").json()["tree"]
    assert directory[0] == node
    assert directory[1]["loaded"] is False
    assert directory[1]["children"] == []


def test_course_state_is_per_user(course_api):

    api = course_api
    first = _expand(api)
    media = api.runtime.services.require("input")
    class_id = first["tree"][0]["children"][0]["id"]
    meta = {"class_id": class_id, "sources": ["https://media.invalid/a"]}
    with user_context("u-course"):
        path = media.cache_path(meta, 0, meta["sources"][0])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"recording")
        media.save_metadata(meta, user_id="u-course")
        assert media.recording_path(class_id, 1) == path
    with user_context("u-other"):
        assert media.get_classes() == []
        assert media.cache_path(meta, 0, meta["sources"][0]) != path
        assert media.get_class(class_id, resolve_media=False) == {"class_id": class_id}
    assert api.runtime.central_db.owns_scope("u-course", "class", class_id)
    assert not api.runtime.central_db.owns_scope("u-other", "class", class_id)


def test_repeat_expansion_uses_success_cache(course_api):
    api = course_api
    first = _expand(api)
    assert _expand(api) == first
    assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]


def test_empty_course_expansion_is_cached(course_api):
    api = course_api
    api.recordings["42"] = []
    api.lives = []
    first = _expand(api)
    assert first["tree"][0]["loaded"] is True
    assert first["tree"][0]["children"] == []
    assert _expand(api) == first
    assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]


def test_refresh_invalidates_without_loading_unexpanded_courses(course_api):
    api = course_api
    first = _expand(api)
    other = _expand(api, "99")
    refreshed = api.client.post("/api/input/refresh").json()
    assert all(node["loaded"] is False for node in refreshed["tree"])
    assert refreshed["tree"][0]["children"] == first["tree"][0]["children"]
    assert refreshed["tree"][1]["children"] == other["tree"][0]["children"]
    assert api.calls[-1] == ("courses",)
    _expand(api)
    assert api.calls == [
        ("courses",),
        ("recordings", "42"),
        ("lives",),
        ("recordings", "99"),
        ("lives",),
        ("courses",),
        ("recordings", "42"),
        ("lives",),
    ]
    directory = api.client.get("/api/input/tree").json()["tree"]
    assert directory[0]["loaded"] is True
    assert directory[1]["loaded"] is False
    assert directory[1]["children"] == other["tree"][0]["children"]


@pytest.mark.parametrize("failure", ["recording_error", "live_error"])
def test_failure_preserves_classes_returns_errors_and_allows_retry(course_api, failure):
    api = course_api
    first = _expand(api)
    other = _expand(api, "99")
    api.client.post("/api/input/refresh")
    setattr(api, failure, "Course loading failed")
    failed = _expand(api)
    assert len(failed["errors"]) == 1
    assert failed["tree"][0]["loaded"] is False
    assert failed["tree"][0]["children"] == first["tree"][0]["children"]
    assert failed["classes"] == other["classes"]
    assert [call for call in api.calls if call == ("recordings", "42")] == [
        ("recordings", "42"),
        ("recordings", "42"),
    ]
    setattr(api, failure, None)
    retried = _expand(api)
    assert retried["errors"] == []
    assert retried["tree"][0]["loaded"] is True
    assert retried["tree"][0]["children"] == first["tree"][0]["children"]
    assert retried["classes"] == other["classes"]
    assert len([call for call in api.calls if call == ("recordings", "42")]) == 3


def test_rejected_directory_refresh_preserves_directory_and_classes(course_api):
    api = course_api
    first = _expand(api)
    api.directory_error = "Canvas token rejected"
    refreshed = api.client.post("/api/input/refresh")
    assert refreshed.status_code == 200
    data = refreshed.json()
    assert len(data["errors"]) == 1
    assert [node["id"] for node in data["tree"]] == ["course:42", "course:99"]
    assert data["tree"][0]["children"] == first["tree"][0]["children"]
    assert data["tree"][0]["loaded"] is False
    assert data["classes"] == first["classes"]
    assert api.client.get("/api/input/tree").json() == data
    assert api.calls == [("courses",), ("recordings", "42"), ("lives",), ("courses",)]


def test_unknown_course_does_not_fetch_recordings_or_lives(course_api):
    api = course_api
    assert api.client.get("/api/input/courses/missing/classes").status_code == 404
    assert api.calls == [("courses",)]


def test_class_navigation_after_restart(course_api, tmp_path, monkeypatch):
    api = course_api
    monkeypatch.setattr(
        Catalog,
        "get_recording_streams",
        lambda self, course, video: {"1": f"https://media.invalid/{video}"},
    )
    class_id = next(
        child["id"]
        for child in _expand(api)["tree"][0]["children"]
        if child["action"]["value"]["kind"] == "recording"
    )
    assert not (
        tmp_path / "users" / "u-course" / "classes" / class_id / "meta.json"
    ).exists()
    api.calls.clear()
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), InputPlugin()],
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(
            runtime, client, user_id="u-course", canvas_token="test-token"
        )
        response = client.get(f"/api/input/classes/{class_id}")
        assert response.status_code == 200
        assert response.json()["class_id"] == class_id
        assert "course_name" not in response.json()
        saved = tmp_path / "users" / "u-course" / "classes" / class_id / "meta.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        stored = response.json() | {"course_name": "Saved course"}
        saved.write_text(json.dumps(stored))
        assert "course_name" not in client.get(f"/api/input/classes/{class_id}").json()
        assert response.json()["sources"] == ["https://media.invalid/video-42"]
        assert response.json()["stream_parts"] == [
            {"main": "https://media.invalid/video-42"}
        ]
        assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]
        assert client.get(f"/api/input/classes/{class_id}").status_code == 200
        assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]


def test_missing_navigation_class_only_loads_its_course(course_api):
    api = course_api
    assert api.client.get("/api/input/classes/42-20200101-0800").status_code == 404
    assert api.calls == [("courses",), ("recordings", "42"), ("lives",)]
    api.calls.clear()
    assert api.client.get("/api/input/classes/unknown").status_code == 404
    assert api.calls == []


def test_navigation_class_authorization_failure_can_retry(course_api, monkeypatch):
    api = course_api
    monkeypatch.setattr(
        Catalog,
        "get_recording_streams",
        lambda self, course, video: {"1": "https://media.invalid/video"},
    )
    api.recording_error = "fixture-error"
    assert api.client.get("/api/input/classes/42-20240101-0800").status_code == 409
    api.recording_error = None
    assert api.client.get("/api/input/classes/42-20240101-0800").status_code == 200


@pytest.mark.parametrize("auto_note", [False, True])
def test_auto_note_controls_note_generation(course_api, monkeypatch, auto_note):
    monkeypatch.setattr(
        Catalog,
        "get_recording_streams",
        lambda *args: pytest.fail("Unexpected resolution"),
    )
    scheduled = []

    def capture(plugin, meta):
        scheduled.append(meta)
        return {"ok": True}

    monkeypatch.setattr(PrepareService, "_schedule", capture)
    response = course_api.client.post(
        "/api/prepare/classes/42-20240101-0800/start", json={"auto_note": auto_note}
    )
    assert response.status_code == 200
    assert len(scheduled) == 1
    assert scheduled[0]["auto_note"] is auto_note
    assert course_api.calls == []


@pytest.mark.parametrize("stage", ["resolve", "probe"])
def test_start_publishes_before_blocked_media_work(
    course_api, monkeypatch, tmp_path, stage
):
    from concurrent.futures import ThreadPoolExecutor

    entered, release, killed = threading.Event(), threading.Event(), threading.Event()
    class_id = next(
        child["id"]
        for child in _expand(course_api)["tree"][0]["children"]
        if child["action"]["value"]["kind"] == "recording"
    )

    def resolve(self, course, video):
        if stage == "resolve":
            entered.set()
            assert release.wait(2)
        return {"1": "https://media.invalid/video"}

    resolve_media = InputPlugin._resolve_media

    def cancellable_resolve(plugin, meta, ctx=None):
        if ctx is not None and stage == "resolve":
            ctx.on_cancel(release.set)
        return resolve_media(plugin, meta, ctx)

    monkeypatch.setattr(InputPlugin, "_resolve_media", cancellable_resolve)

    class Process:
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9
            killed.set()
            release.set()

        def communicate(self):
            entered.set()
            assert release.wait(2)
            return b'{"format":{"duration":"10"}}', b""

    monkeypatch.setattr(Catalog, "get_recording_streams", resolve)
    monkeypatch.setattr("subprocess.Popen", lambda *args, **kwargs: Process())
    with ThreadPoolExecutor(max_workers=2) as pool:
        start = pool.submit(
            course_api.client.post,
            f"/api/prepare/classes/{class_id}/start",
            json={"auto_note": False},
        )
        try:
            response = start.result(timeout=1)
            assert response.status_code == 200
            assert entered.wait(1)
            state = course_api.client.get("/api/scheduler/state").json()
            phase = state["phases"][0]
            assert phase["state"] == "running"
            assert phase["meta"]["initialization"]["stage"] == stage
            assert phase["groups"] == []
            assert not (
                tmp_path / "users" / "u-course" / "classes" / class_id / "meta.json"
            ).exists()
            assert course_api.client.get("/api/input/tree").status_code == 200
            metadata = course_api.client.get(
                f"/api/input/classes/{class_id}?resolve_media=false"
            )
            assert metadata.status_code == 200
            assert metadata.json()["class_id"] == class_id
            duplicate = course_api.client.post(
                f"/api/prepare/classes/{class_id}/start", json={"auto_note": False}
            )
            assert duplicate.status_code == 409
            cancel = pool.submit(
                course_api.client.post,
                f"/api/scheduler/phases/{class_id}/prepare/cancel",
            )
            assert cancel.result(timeout=1).status_code == 200
            assert killed.is_set() == (stage == "probe")
            phase = course_api.client.get("/api/scheduler/state").json()["phases"][0]
            assert phase["meta"]["cancelled"] is True
            assert phase["state"] == "completed"
            assert phase["groups"] == []
        finally:
            release.set()


@pytest.mark.parametrize("kind", ["live", "recording", "local", "empty"])
@user_context("student")
def test_media_parts_preserve_each_view(tmp_path, kind):
    plugin = InputPlugin()
    plugin._settings = FakeSettings(specs=_INPUT_SETTINGS)
    plugin._state().catalog = SimpleNamespace(
        get_live_devices=lambda live_id: [{"url": "live-main"}, {"url": "live-screen"}],
        get_recording_streams=lambda course, video: {
            "1": f"main-{video}",
            "2": f"screen-{video}",
        },
    )
    meta = {"class_id": "class", "kind": "recording"}
    expected = []
    if kind == "live":
        meta.update(kind="live", live_id="live")
        expected = [{"main": "live-main", "screen": "live-screen"}]
    elif kind == "recording":
        meta.update(course_id="course", videos=["a", "b"])
        expected = [
            {"main": "main-a", "screen": "screen-a"},
            {"main": "main-b", "screen": "screen-b"},
        ]
    elif kind == "local":
        meta.update(sources=[str(tmp_path / "local.mp4")])
        expected = [{"main": "/api/input/classes/class/media?part=0"}]
    assert plugin._resolve_media(meta)["stream_parts"] == expected
