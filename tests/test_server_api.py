from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from tests.support import seed_authenticated_client


def _make_client(tmp_path: Path) -> tuple[TestClient, object]:
    cfg = AppConfig(data_dir=tmp_path, cookie_secure=False)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    app = create_app(rt)
    client = TestClient(app)
    seed_authenticated_client(rt, client, user_id="u-api")
    return client, rt


def test_agent_session_logs(tmp_path):
    from core.agent_types import AgentEventType, IPCMethod
    from tests.test_agent import ScriptedRuntime, _make_agent_runtime

    class MessagingRuntime(ScriptedRuntime):
        def call(self, method, **params):
            result = super().call(method, **params)
            return {"accepted": True} if method == IPCMethod.MESSAGE else result

    def script(sdk, params):
        root = params["session_id"]
        for address, role in (
            ("main", "note_writer"),
            ("review", "note_review"),
            ("assistant-1", "note_assistant"),
        ):
            data = {
                "block": {
                    "id": "1",
                    "kind": "text",
                    "status": "completed",
                    "text": address,
                }
            }
            name = "agent.execution"
            if address != "main":
                data.update(event=name, child_id=f"{root}-{address}", role=role)
                name = "agent.subagent"
            yield {"type": "event", "name": name, "data": data}
            if address != "main":
                yield {
                    "type": "event",
                    "name": name,
                    "data": {
                        "child_id": f"{root}-{address}",
                        "role": role,
                        "event": "agent.run.ready",
                    },
                }
        yield {
            "type": "event",
            "name": "agent.subagent",
            "data": {
                "child_id": root + "-assistant-1",
                "role": "note_assistant",
                "finished": True,
            },
        }
        yield {"type": "event", "name": "agent.run.ready", "data": {}}
        yield {"type": "result", "result": {}}

    runtime, agent, sdk, _ = _make_agent_runtime(
        tmp_path, script, runtime_type=MessagingRuntime
    )
    try:
        app = create_app(runtime)
        client = TestClient(app)
        visitor = TestClient(app)
        base = "/api/agent/logs"
        assert client.get(base).status_code == 401
        uid = seed_authenticated_client(runtime, client, user_id="u-api")
        seed_authenticated_client(
            runtime, visitor, user_id="u-visitor", canvas_user_id="10002"
        )
        meta = {"phase": "note", "step_id": "write"}
        with user_context(uid):
            agent.create_session("untracked")
            root = agent.create_session(
                "writer", role="note_writer", class_id="A", meta=meta
            ).id
            other = agent.create_session(
                "other", class_id="A", scope_kind="course", meta=meta
            ).id
        url = f"{base}/{root}"
        payload = {"agent_id": root, "message": "m"}

        def observe(event):
            if event.type == AgentEventType.RUN_READY:
                assert visitor.get(base).json() == []
                assert visitor.get(url).status_code == 404
                assert visitor.post(url + "/message", json=payload).status_code == 404
                for target in (root, root + "-review", root + "-assistant-1"):
                    assert client.post(
                        url + "/message", json={**payload, "agent_id": target}
                    ).json()["accepted"]
                assert (
                    client.post(
                        url + "/message", json={**payload, "agent_id": other}
                    ).status_code
                    == 409
                )

        with user_context(uid):
            assert agent.run(root, "x", on_event=observe).error is None
        assert client.get(base).json() == [
            {"session_id": other, "class_id": "A", "scope_kind": "course", **meta},
            {"session_id": root, "class_id": "A", "scope_kind": "class", **meta},
        ]
        log = client.get(url).json()
        assert not any(a["can_message"] for a in log["agents"].values())
        assert {
            key: value["blocks"][0]["text"] for key, value in log["agents"].items()
        } == {
            root: "main",
            root + "-review": "review",
            root + "-assistant-1": "assistant-1",
        }
        assert client.post(url + "/message", json=payload).status_code == 409
        assert [args for method, args in sdk.calls if method == IPCMethod.MESSAGE] == [
            {"session_id": target, "message": "m"}
            for target in (root, root + "-review", root + "-assistant-1")
        ]
        with user_context(uid):
            agent.close(root)
        assert client.get(url).status_code == 404
        assert client.post(url + "/message", json=payload).status_code == 404
    finally:
        runtime.stop()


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
            [
                "stt.enabled",
                "stt.provider",
                "stt.api_key",
                "stt.google.credentials_json",
                "stt.google.project_id",
                "stt.google.location",
                "stt.aliyun.api_key",
                "stt.aliyun.base_url",
                "stt.tencent.secret_id",
                "stt.tencent.secret_key",
                "stt.tencent.endpoint",
                "stt.google.model",
                "stt.aliyun.model",
                "stt.tencent.engine_model_type",
                "stt.language",
                "stt.google.language_code",
                "stt.google.enable_punctuation",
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
                "notes.supplement_level",
                "notes.system_prompt",
                "notes.review_enabled",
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
        assert "pool.llm" not in items
        assert "learning.embedding_base_url" not in items
        assert "stt.server_url" not in items
        assert "stt.google.credentials_file" not in items
        assert "prepare.video_fps" not in items
        assert items["stt.provider"]["section"] == items["stt.api_key"]["section"]
        assert items["stt.provider"]["section"] != items["stt.language"]["section"]
        assert items["notes.chunk_seconds"]["visible_when"] == {
            "key": "notes.chunks_enabled",
            "values": [True],
        }
        assert items["notes.reviewer_prompt"]["visible_when"] == {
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


def test_reader_graph_publication_and_draft_invalidation(tmp_path: Path) -> None:
    import os
    import threading

    from core.scheduler import PhaseWorkspace, StepGroupSpec, StepSpec
    from plugins.reader import ReaderPlugin

    runtime = build_runtime(
        AppConfig(
            data_dir=tmp_path,
            cookie_secure=False,
            admin_username="admin",
            admin_password="test-admin-password",
        ),
        plugins=[ReaderPlugin()],
    )
    name = "note_knowledge.md"
    graph = "tikz-graphs/open set.svg"
    url = "/api/files/demo/note/tikz-graphs/open%20set.svg"
    markdown = "![open set](<tikz-graphs/open set.svg>)"
    published = PhaseWorkspace(tmp_path, "demo", "note", user_id="u-api").resolve(graph)
    published.parent.mkdir(parents=True)
    published.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" width="10"/>')
    (published.parent.parent / name).write_text(markdown)
    (published.parent / "open set.tex").write_text("source")
    (published.parent / "link.svg").symlink_to(published)
    (published.parent / "dir.svg").mkdir()
    (published.parent / "dir.svg" / "nested.svg").write_bytes(published.read_bytes())
    ready = threading.Event()
    release = threading.Event()

    def write(ctx):
        ctx.workspace.path(name).write_text(markdown)
        ctx.workspace.path(graph).parent.mkdir()
        ready.set()
        release.wait(10)

    def check_svg(response, expected):
        assert response.status_code == 200
        assert response.content == expected
        assert response.headers["content-type"] == "image/svg+xml"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-security-policy"] == (
            "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        )

    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        runtime.central_db.register_scope("u-api", "class", "demo")

        def versions(kind, path, **params):
            response = client.get(
                "/api/reader/content",
                params={
                    "class_id": "demo",
                    "phase": "note",
                    "source_kind": kind,
                    "path": path,
                    **params,
                },
            )
            assert response.status_code == 200
            content = response.json()
            assert content["markdown"] == markdown
            assert content["readonly"] is (kind == "draft")
            return content["graph_versions"]

        version = str(published.stat().st_mtime_ns)
        assert versions("published", name) == {graph: version}
        check_svg(client.get(url, params={"v": version}), published.read_bytes())
        assert client.get(url.replace("open%20set", "missing")).status_code == 404
        source = client.get("/api/files/demo/note/tikz-graphs/open%20set.tex")
        assert source.text == "source"
        assert "content-security-policy" not in source.headers
        runtime.scheduler.create_phase(
            "demo",
            "note",
            [StepGroupSpec("write", (StepSpec("write", write),))],
            user_id="u-api",
        )
        try:
            assert ready.wait(2)
            (entry,) = client.get("/api/reader/documents/demo").json()["drafts"]
            draft_path = entry["path"]
            draft = (tmp_path / "tmp/u-api/class/demo/note" / draft_path).parent / graph
            query = {"step_id": "write"}
            assert versions("draft", draft_path, **query) == {}
            assert client.get(url, params=query).status_code == 404
            for width in (20, 30):
                data = f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}"/>'
                draft.write_text(data)
                timestamp = 1_700_000_000_000_000_000 + width * 1_000_000_000
                os.utime(draft, ns=(timestamp, timestamp))
                assert versions("draft", draft_path, **query) == {graph: str(timestamp)}
                response = client.get(url, params={**query, "v": str(timestamp)})
                check_svg(response, data.encode())
            draft.unlink()
            assert versions("draft", draft_path, **query) == {}
            assert client.get(url, params=query).status_code == 404
            assert versions("published", name) == {graph: version}
            check_svg(client.get(url), published.read_bytes())
        finally:
            release.set()


@pytest.mark.parametrize(
    ("phase", "kind", "path"),
    [
        ("prepare", "published", "note_knowledge.md"),
        ("note", "chunk", "chunks/0000/note_knowledge.md"),
        ("note", "draft", "other-12345678/note_knowledge.md"),
    ],
)
def test_reader_excludes_graphs_outside_full_notes(tmp_path, phase, kind, path):
    from plugins.reader import ReaderPlugin

    runtime = build_runtime(
        AppConfig(
            data_dir=tmp_path,
            cookie_secure=False,
            admin_username="admin",
            admin_password="test-admin-password",
        ),
        plugins=[ReaderPlugin()],
    )
    params = {"class_id": "demo", "source_kind": kind, "phase": phase, "path": path}
    root = tmp_path / "users/u-api/classes/demo/phases"
    if kind == "draft":
        root = tmp_path / "tmp/u-api/class/demo"
        params["step_id"] = "other"
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        runtime.central_db.register_scope("u-api", "class", "demo")
        note = root / phase / path
        graphs = note.parent / "tikz-graphs"
        graphs.mkdir(parents=True)
        note.write_text("Plain note")
        (graphs / "unused.svg").write_text("<svg/>")
        response = client.get("/api/reader/content", params=params)
        assert response.status_code == 200
        assert response.json()["graph_versions"] == {}


def test_local_media_and_worker_websocket_events(tmp_path: Path, monkeypatch) -> None:
    import json
    import threading

    from plugins.input import InputPlugin
    from plugins.reader import ReaderPlugin
    from plugins.settings import SettingsPlugin

    monkeypatch.setenv("CANVAS_TOKEN", "")
    runtime = build_runtime(
        AppConfig(
            data_dir=tmp_path,
            cookie_secure=False,
            admin_username="admin",
            admin_password="test-admin-password",
        ),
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
                target=lambda: runtime.bus.emit(
                    "reader.updated", user_id="u-api", class_id="class"
                )
            )
            thread.start()
            thread.join()
            assert websocket.receive_json() == {
                "type": "reader.updated",
                "payload": {"class_id": "class"},
            }
            runtime.bus.emit(
                "agent.log.updated", user_id="u-other", session_id="private"
            )
            runtime.bus.emit(
                "agent.log.updated",
                user_id="u-api",
                session_id="own",
                sessions_changed=True,
            )
            assert websocket.receive_json() == {
                "type": "agent.log.updated",
                "payload": {"session_id": "own", "sessions_changed": True},
            }
            state = runtime.scheduler.user_snapshot("u-api").model_dump()
            runtime.bus.emit("scheduler.updated", state=state)
            assert websocket.receive_json() == {
                "type": "scheduler.updated",
                "payload": state,
            }


def test_invalid_scheduler_order_returns_client_error(tmp_path: Path) -> None:
    runtime = build_runtime(AppConfig(data_dir=tmp_path, cookie_secure=False))
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        response = client.post(
            "/api/scheduler/phases/reorder",
            json={
                "order": [
                    {"scope": {"kind": "class", "id": "missing"}, "phase": "note"}
                ]
            },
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
        AppConfig(
            data_dir=tmp_path,
            cookie_secure=False,
            admin_username="admin",
            admin_password="test-admin-password",
        ),
        plugins=[SettingsPlugin(), InputPlugin()],
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(
            runtime, client, user_id="u-api", canvas_token="invalid-token"
        )
        assert client.get("/api/bootstrap").status_code == 200
        assert client.get("/api/settings").status_code == 200
        tree = client.get("/api/input/tree")
        assert tree.status_code == 200
        assert len(tree.json()["errors"]) == 1
        assert tree.json()["tree"] == []
        assert client.get("/api/bootstrap").status_code == 200


def test_unschedulable_queue_emits_one_error_toast(tmp_path: Path):
    from core.scheduler import StepGroupSpec, StepSpec

    runtime = build_runtime(AppConfig(data_dir=tmp_path, cookie_secure=False))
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
        AppConfig(
            data_dir=tmp_path,
            cookie_secure=False,
            admin_username="admin",
            admin_password="test-admin-password",
        ),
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
            assert (
                tmp_path / "users" / "u-api" / "settings.json"
            ).read_bytes() == persisted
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
        provider = client.get("/api/llm/catalog").json()["providers"][0]["id"]
        response = client.post(
            "/api/llm/credentials",
            json={"provider": provider, "api_key": synthetic_key},
        )
        assert response.status_code == 200
        assert synthetic_key not in response.text
        catalog = client.get("/api/llm/catalog")
        assert catalog.json()["providers"][0]["configured"] is True
        assert synthetic_key not in catalog.text
        response = client.delete(f"/api/llm/credentials/{provider}")
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert synthetic_key not in response.text
        assert (
            client.get("/api/llm/catalog").json()["providers"][0]["configured"] is False
        )
    rt2 = _llm_api_runtime(tmp_path)
    with TestClient(create_app(rt2)) as client:
        seed_authenticated_client(rt2, client, user_id="u-api")
        response = client.get("/api/llm/catalog")
        assert response.json()["providers"][0]["configured"] is False
        assert synthetic_key not in response.text


@pytest.mark.parametrize("force", [None, False, True])
def test_llm_login_forwards_force(tmp_path: Path, monkeypatch, force) -> None:
    runtime = _llm_api_runtime(tmp_path)
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(runtime, client, user_id="u-api")
        assert (
            client.post(
                "/api/admin/auth/login",
                json={"username": "admin", "password": "test-admin-password"},
            ).status_code
            == 200
        )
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

    runtime = build_runtime(AppConfig(data_dir=tmp_path, cookie_secure=False))
    runtime.scheduler.create_phase(
        "class",
        "prepare",
        [StepGroupSpec("group", (StepSpec("step", run),))],
        user_id="u-api",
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
