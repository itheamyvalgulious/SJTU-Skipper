from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.runtime import build_runtime
from core.context import user_context
from plugins.builtin import builtin_plugins
from tests.support import TEST_MASTER_KEY, seed_authenticated_client


def _make_client(tmp_path: Path) -> tuple[TestClient, object]:
    cfg = AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    app = create_app(rt)
    client = TestClient(app)
    seed_authenticated_client(rt, client, user_id="u-api")
    return client, rt


def test_bootstrap_settings_llm_learning_preferences_and_files(tmp_path: Path) -> None:
    client, rt = _make_client(tmp_path)
    try:
        assert client.get("/api/health").json()["ok"] is True

        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200
        boot_data = boot.json()
        assert "plugins" in boot_data
        assert "teaching" not in boot_data["plugins"]
        assert "conversation" not in boot_data["plugins"]
        pool_ids = {pool["id"] for pool in boot_data["scheduler"]["pools"]}
        assert {"stt", "download"}.issubset(pool_ids)

        # Settings (including dynamic pool.* quotas)
        settings_resp = client.get("/api/settings")
        assert settings_resp.status_code == 200
        settings_data = settings_resp.json()
        assert "groups" in settings_data
        assert "values" in settings_data
        group_names = [group["name"] for group in settings_data["groups"]]
        assert group_names == sorted(group_names)
        items = {
            item["key"]: item
            for group in settings_data["groups"]
            for item in group["items"]
        }
        for keys in (
            ["input.canvas_base_url", "input.canvas_token"],
            [
                "learning.embedding_base_url",
                "learning.embedding_api_key",
                "learning.embedding_model",
            ],
            [
                "stt.enabled",
                "stt.provider",
                "stt.server_url",
                "stt.api_key",
                "stt.google.credentials_json",
                "stt.google.credentials_file",
                "stt.google.project_id",
                "stt.google.location",
                "stt.aliyun.api_key",
                "stt.aliyun.base_url",
                "stt.tencent.secret_id",
                "stt.tencent.secret_key",
                "stt.tencent.endpoint",
                "stt.chunk_seconds",
                "stt.google.model",
                "stt.aliyun.model",
                "stt.tencent.engine_model_type",
                "stt.language",
                "stt.google.language_code",
                "stt.google.enable_punctuation",
                "stt.timeout",
                "stt.max_attempts",
                "stt.tencent.poll_interval",
            ],
            [
                "vlm.enabled",
                "vlm.chunk_seconds",
                "vlm.fps",
                "vlm.window_seconds",
                "vlm.fusion",
                "vlm.max_frames",
                "vlm.history_windows",
                "vlm.board_recall_top_k",
            ],
            [
                "notes.chunks_enabled",
                "notes.chunk_seconds",
                "notes.overlap_seconds",
                "notes.chunk_system_prompt",
                "notes.generation_mode",
                "notes.supplement_rules",
                "notes.assess_window_blocks",
                "notes.system_prompt",
                "notes.review_enabled",
                "notes.review_max_rounds",
                "notes.reviewer_prompt",
            ],
        ):
            group = next(
                group
                for group in settings_data["groups"]
                if any(item["key"] == keys[0] for item in group["items"])
            )
            assert [item["key"] for item in group["items"]] == keys
            assert [items[key]["order"] for key in keys] == sorted(
                items[key]["order"] for key in keys
            )
            sections = [items[key]["section"] for key in keys]
            runs = [
                section
                for index, section in enumerate(sections)
                if index == 0 or section != sections[index - 1]
            ]
            assert len(runs) == len(set(runs))
        assert items["stt.provider"]["section"] == items["stt.server_url"]["section"]
        assert items["stt.provider"]["section"] != items["stt.chunk_seconds"]["section"]
        assert items["stt.chunk_seconds"]["section"] != items["stt.timeout"]["section"]
        assert items["notes.chunk_seconds"]["visible_when"] == {
            "key": "notes.chunks_enabled",
            "values": [True],
        }
        assert items["notes.review_max_rounds"]["visible_when"] == {
            "key": "notes.review_enabled",
            "values": [True],
        }
        updated_settings = client.put(
            "/api/settings",
            json={
                "values": {
                    "notes.chunks_enabled": False,
                    "notes.chunk_seconds": 720,
                    "notes.review_enabled": False,
                }
            },
        )
        assert updated_settings.status_code == 200
        updated_data = updated_settings.json()
        assert updated_data["groups"] == settings_data["groups"]
        assert updated_data["values"]["notes.chunks_enabled"] is False
        assert updated_data["values"]["notes.chunk_seconds"] == 720
        assert updated_data["values"]["notes.review_enabled"] is False

        # Learning CRUD
        created_learning = client.post(
            "/api/learning",
            json={
                "topic": "Linear Algebra",
                "level": "proficient",
                "evidence": "quiz 100",
            },
        )
        assert created_learning.status_code == 200
        rec_id = created_learning.json()["id"]
        assert len(client.get("/api/learning?q=Linear").json()) == 1
        assert client.get("/api/learning").json()[0]["id"] == rec_id
        assert client.delete(f"/api/learning/{rec_id}").status_code == 200

        # Preferences CRUD
        created_pref = client.post(
            "/api/preferences",
            json={"scope": "notes", "text": "Keep proofs concise."},
        )
        assert created_pref.status_code == 200
        assert created_pref.json()["ok"] is True
        prefs = client.get("/api/preferences").json()
        matched = [
            item
            for item in prefs["confirmed"]
            if item["text"] == "Keep proofs concise."
        ]
        assert len(matched) == 1
        pref_id = matched[0]["id"]
        assert client.delete(f"/api/preferences/{pref_id}").status_code == 200

        # Scheduler state & file path traversal protection
        sched = client.get("/api/scheduler/state")
        assert sched.status_code == 200
        rt.central_db.register_scope("u-api", "class", "cls1")
        assert client.get("/api/files/cls1/prepare/../../etc/passwd").status_code == 404
    finally:
        rt.stop()


def test_local_media_and_worker_websocket_events(tmp_path: Path, monkeypatch) -> None:
    import json
    import threading

    from plugins.input import InputPlugin
    from plugins.reader import ReaderPlugin
    from plugins.settings import SettingsPlugin

    monkeypatch.setenv("CANVAS_TOKEN", "")
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False),
        plugins=[SettingsPlugin(), ReaderPlugin(), InputPlugin()],
    )
    media = tmp_path / "lecture.mp4"
    media.write_bytes(b"local-video")
    meta = tmp_path / "users" / "u-api" / "classes" / "class" / "meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(
        json.dumps({"class_id": "class", "title": "Lecture", "sources": [str(media)]})
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        runtime.central_db.register_scope("u-api", "class", "class")
        response = client.get("/api/input/classes/class/media")
        assert response.content == b"local-video"
        assert client.get("/api/input/classes/class/media?part=1").status_code == 404
        with client.websocket_connect("/ws") as websocket:
            initial = websocket.receive_json()
            assert initial["type"] == "scheduler.updated"
            assert isinstance(initial["payload"]["pools"], list)
            assert websocket.receive_json()["type"] == "quota.updated" 
            thread = threading.Thread(
                target=lambda: runtime.bus.emit("reader.updated", user_id="u-api", class_id="class")
            )
            thread.start()
            thread.join()
            assert websocket.receive_json() == {
                "type": "reader.updated",
                "payload": {"class_id": "class"},
            }
            state = runtime.scheduler.user_snapshot("u-api").model_dump()
            runtime.bus.emit("scheduler.updated", state=state)
            assert websocket.receive_json() == {
                "type": "scheduler.updated",
                "payload": state,
            }


def test_invalid_scheduler_order_returns_client_error(tmp_path: Path) -> None:
    runtime = build_runtime(AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False))
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        response = client.post(
            "/api/scheduler/phases/reorder",
            json={"order": [{"class_id": "missing", "phase": "note"}]},
        )
        assert response.status_code == 400


def test_canvas_auth_failure_does_not_block_bootstrap_or_settings(
    tmp_path: Path, monkeypatch
) -> None:
    from integrations.sjtu_canvas import InputError
    from plugins.input import InputPlugin
    from plugins.input.catalog import Catalog
    from plugins.settings import SettingsPlugin

    monkeypatch.setenv("CANVAS_TOKEN", "invalid-token")

    def reject_auth(self):
        raise InputError("Canvas token is invalid")

    monkeypatch.setattr(Catalog, "list_courses", reject_auth)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False),
        plugins=[SettingsPlugin(), InputPlugin()],
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api", canvas_token="invalid-token")
        assert client.get("/api/bootstrap").status_code == 200
        assert client.get("/api/settings").status_code == 200
        tree = client.get("/api/input/tree")
        assert tree.status_code == 200
        assert len(tree.json()["errors"]) == 1
        assert tree.json()["tree"] == []
        assert client.get("/api/bootstrap").status_code == 200


def test_unschedulable_queue_emits_one_error_toast(tmp_path: Path):
    from core.scheduler import StepGroupSpec, StepSpec

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False)
    )
    runtime.scheduler.register_pool("test", "resource", "Resource", default_limit=1)
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        with client.websocket_connect("/ws") as websocket:
            assert websocket.receive_json()["type"] == "scheduler.updated"
            assert websocket.receive_json()["type"] == "quota.updated"
            runtime.scheduler.create_phase(
                "class",
                "custom",
                (
                    StepGroupSpec(
                        "group",
                        (
                            StepSpec(
                                "work",
                                lambda ctx: None,
                                quota_fn=lambda ctx: {"resource": 2},
                            ),
                        ),
                    ),
                ),
                user_id="u-api",
            )
            messages = []
            while not messages or messages[-1]["type"] != "toast":
                messages.append(websocket.receive_json())
            assert messages[-1]["payload"]["level"] == "error"
            phase = client.get("/api/scheduler/state").json()["phases"][0]
            assert phase["state"] == "completed"
            assert phase["meta"]["cancelled"] is True
            runtime.scheduler.set_pool_limit("resource", 3)
            assert websocket.receive_json()["type"] == "scheduler.updated"
            runtime.bus.emit("reader.updated", user_id="u-api", class_id="sentinel")
            assert websocket.receive_json() == {
                "type": "reader.updated",
                "payload": {"class_id": "sentinel"},
            }


def _llm_api_runtime(tmp_path: Path):
    from plugins.llm_core.plugin import LLMPlugin
    from plugins.settings import SettingsPlugin

    return build_runtime(
        AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False),
        plugins=[SettingsPlugin(), LLMPlugin()],
    )


def test_llm_configuration_roundtrip_restart_and_rejection(tmp_path: Path) -> None:
    definition = {
        "models": {
            "providers": {
                "local": {
                    "baseUrl": "http://127.0.0.1:1/v1",
                    "api": "openai-completions",
                    "auth": "apiKey",
                    "headers": {"X-Route": "local"},
                    "compat": {"extraBody": {"nested": {"enabled": True}}},
                    "modelOverrides": {"proof": {"maxTokens": 2000}},
                    "extensions": {"routing": {"enabled": True}},
                    "models": [
                        {
                            "id": "proof",
                            "input": ["text", "image"],
                            "reasoning": True,
                            "contextWindow": 32000,
                            "maxTokens": 4096,
                            "cost": {
                                "input": 1,
                                "output": 2,
                                "cacheRead": 0.1,
                                "cacheWrite": 0.2,
                            },
                            "thinking": {
                                "mode": "effort",
                                "efforts": ["low", "high"],
                                "defaultLevel": "low",
                            },
                            "headers": {"X-Model": "proof"},
                            "compat": {"supportsDeveloperRole": False},
                            "supportsTools": True,
                            "extensions": {"route": [1, 2]},
                        }
                    ],
                }
            },
            "providerIcons": {"local": "cpu"},
            "extensions": {"routing": ["local"]},
        },
        "roles": {"default": "local/proof:high", "compaction": "@default:low"},
    }
    runtime = _llm_api_runtime(tmp_path)
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        response = client.put("/api/llm/configuration", json=definition)
        assert response.status_code == 200
        assert response.json()["definitions"] == definition
        assert response.json()["roles"]["compaction"]["thinkingLevel"] == "low"
        patch = {
            "headers": {"X-Route": "updated"},
            "compat": {"extraBody": {"nested": {"enabled": False}}},
            "modelOverrides": {"proof": {"maxTokens": 3000}},
            "extensions": {"routing": {"enabled": False}},
        }
        response = client.post("/api/llm/providers", json={"id": "local", **patch})
        assert response.status_code == 200
        definition["models"]["providers"]["local"].update(patch)
        assert response.json()["definitions"] == definition
        persisted = (tmp_path / "users" / "u-api" / "settings.json").read_bytes()
        for invalid in ("model", "role", "cycle"):
            candidate = deepcopy(definition)
            candidate["models"]["providers"]["local"]["headers"] = {
                "X-Route": "invalid"
            }
            if invalid == "model":
                candidate["models"]["providers"]["local"]["models"][0]["id"] = ""
            elif invalid == "role":
                candidate["roles"]["default"] = "local/missing"
            else:
                candidate["roles"] = {
                    "default": "@compaction",
                    "compaction": "@default",
                }
            response = client.put("/api/llm/configuration", json=candidate)
            assert response.status_code in (400, 409)
            assert client.get("/api/llm/catalog").json()["definitions"] == definition
            assert (tmp_path / "users" / "u-api" / "settings.json").read_bytes() == persisted
        assert (
            client.put(
                "/api/llm/configuration", json={"models": [], "roles": {}}
            ).status_code
            == 422
        )
    restarted_rt = _llm_api_runtime(tmp_path)
    with TestClient(create_app(restarted_rt)) as client:
        seed_authenticated_client(restarted_rt, client, user_id="u-api")
        response = client.get("/api/llm/catalog")
        assert response.status_code == 200
        assert response.json()["definitions"] == definition


def test_llm_credentials_delete_persists_without_exposing_key(tmp_path: Path) -> None:
    synthetic_key = "synthetic-credential-for-api-test"
    rt1 = _llm_api_runtime(tmp_path)
    with TestClient(create_app(rt1)) as client:
        seed_authenticated_client(rt1, client, user_id="u-api")
        create_resp = client.post(
            "/api/llm/providers",
            json={
                "id": "byok",
                "base_url": "https://byok.example/v1",
                "api": "openai-completions",
                "auth": "apiKey",
                "models": [
                    {
                        "id": "test-model",
                        "input": ["text"],
                        "contextWindow": 32000,
                        "maxTokens": 4096,
                    }
                ],
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        provider = "byok"
        response = client.post(
            "/api/llm/credentials",
            json={"provider": provider, "api_key": synthetic_key},
        )
        assert response.status_code == 200
        assert synthetic_key not in response.text
        catalog = client.get("/api/llm/catalog")
        assert (
            next(p for p in catalog.json()["providers"] if p["id"] == provider)[
                "configured"
            ]
            is True
        )
        assert synthetic_key not in catalog.text
        response = client.delete(f"/api/llm/credentials/{provider}")
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert synthetic_key not in response.text
        assert (
            next(
                p
                for p in client.get("/api/llm/catalog").json()["providers"]
                if p["id"] == provider
            )["configured"]
            is False
        )
    rt2 = _llm_api_runtime(tmp_path)
    with TestClient(create_app(rt2)) as client:
        seed_authenticated_client(rt2, client, user_id="u-api")
        response = client.get("/api/llm/catalog")
        assert (
            next(p for p in response.json()["providers"] if p["id"] == provider)[
                "configured"
            ]
            is False
        )
        assert synthetic_key not in response.text


@pytest.mark.parametrize("force", [None, False, True])
def test_llm_login_forwards_force(tmp_path: Path, monkeypatch, force) -> None:
    runtime = _llm_api_runtime(tmp_path)
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api", is_admin=True)
        service = runtime.services.require("llm")
        calls = []

        def start_login(provider, *, force):
            calls.append((provider, force))
            return {"ok": True}

        monkeypatch.setattr(service._plugin, "_start_login", start_login)
        body = {"provider": "opencode"}
        if force is not None:
            body["force"] = force
        response = client.post("/api/llm/opencode/login", json=body)
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert calls == [("opencode", force if force is not None else False)]


def test_scheduler_progress_websocket_and_reconnect_snapshot(tmp_path):
    import threading

    from core.scheduler import StepGroupSpec, StepSpec

    entered, release = threading.Event(), threading.Event()

    def run(ctx):
        entered.set()
        assert release.wait(2)

    runtime = build_runtime(AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False))
    runtime.scheduler.create_phase(
        "class", "prepare", [StepGroupSpec("group", (StepSpec("step", run),))], user_id="u-api"
    )
    try:
        with TestClient(create_app(runtime)) as client:
            seed_authenticated_client(runtime, client, user_id="u-api")
            assert entered.wait(2)
            with client.websocket_connect("/ws") as websocket:
                assert websocket.receive_json()["type"] == "scheduler.updated"
                assert websocket.receive_json()["type"] == "quota.updated"
                before = (tmp_path / "scheduler_state.json").read_bytes()
                worker = threading.Thread(
                    target=lambda: runtime.scheduler.report_phase_progress(
                        "class",
                        "prepare",
                        "download",
                        {"completed": 4, "total": 8, "unit": "bytes"},
                        user_id="u-api",
                    )
                )
                worker.start()
                worker.join()
                assert websocket.receive_json() == {
                    "type": "scheduler.progress",
                    "payload": {
                        "scope": {"kind": "class", "id": "class"},
                        "class_id": "class",
                        "phase": "prepare",
                        "target": "phase",
                        "name": "download",
                        "progress": {"completed": 4, "total": 8, "unit": "bytes"},
                    },
                }
                assert (tmp_path / "scheduler_state.json").read_bytes() == before
            with client.websocket_connect("/ws") as websocket:
                state = websocket.receive_json()
                assert state["type"] == "scheduler.updated"
                assert state["payload"]["phases"][0]["meta"]["progress"][
                    "download"
                ] == {
                    "completed": 4,
                    "total": 8,
                    "unit": "bytes",
                }
            release.set()
    finally:
        release.set()
