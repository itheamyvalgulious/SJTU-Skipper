from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from config import load_config
from core.auth import CanvasIdentity
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from tests.support import seed_authenticated_client


def test_config_yaml_server_panel_scope_separation_and_platform_llm(
    tmp_path: Path,
) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        f"""
server:
  data_dir: "{tmp_path / "data"}"
  enable_stt: true
  enable_vlm: true
  enable_notes: false
  enable_semester: false
  enable_input: true
platform_llm:
  provider_id: "platform"
  base_url: "https://models.sjtu.edu.cn/api/v1"
  api: "openai-completions"
  api_key: "sk-sjtu-platform-test"
  models:
    - id: "qwen"
      input: ["text", "image"]
      reasoning: false
      contextWindow: 256000
      maxTokens: 32768
  roles:
    default: "platform/qwen"
server_settings:
  pool.llm: 18
  learning.embedding_model: "bge-m3"
  stt.server_url: "http://127.0.0.1:9766"
user_defaults:
  stt.language: "English"
""",
        encoding="utf-8",
    )

    cfg = load_config(config_file=cfg_file)
    cfg.cookie_secure = False
    rt = build_runtime(
        cfg,
        plugins=builtin_plugins(cfg),
        canvas_verifier=lambda tok, _u: CanvasIdentity(
            canvas_user_id="1001",
            login_id="stu1",
            display_name="Stu 1",
        ),
    )
    rt.start()
    try:
        app = create_app(rt)
        with (
            TestClient(app, base_url="https://testserver") as stu_client,
            TestClient(app, base_url="https://testserver") as admin_client,
        ):
            # Student logs in via Canvas
            assert (
                stu_client.post(
                    "/api/auth/login", json={"canvas_token": "tok"}
                ).status_code
                == 200
            )
            user_settings = stu_client.get("/api/settings").json()
            user_keys = {
                item["key"] for g in user_settings["groups"] for item in g["items"]
            }
            assert user_settings["values"]["stt.language"] == "English"
            # Server-scoped settings must not leak into user settings
            for server_key in (
                "pool.llm",
                "pool.stt",
                "pool.download",
                "pool.ffmpeg",
                "stt.server_url",
                "stt.chunk_seconds",
                "stt.timeout",
                "stt.max_attempts",
                "stt.google.credentials_file",
                "prepare.download_chunk_seconds",
                "prepare.video_fps",
            ):
                assert server_key not in user_keys
                assert server_key not in user_settings["values"]

            # Student cannot modify server-scoped settings
            forbidden = stu_client.put(
                "/api/settings", json={"values": {"pool.llm": 999}}
            )
            assert forbidden.status_code == 403

            # Admin endpoints reject student session with 403
            assert stu_client.get("/api/admin/settings").status_code == 403
            assert stu_client.get("/api/admin/platform-llm").status_code == 403

            assert admin_client.get("/api/admin/settings").status_code == 401
            seed_authenticated_client(
                rt,
                admin_client,
                user_id="manager",
                canvas_user_id="2002",
                roles={"root"},
            )

            # Admin reads server settings & updates scheduler pool live
            srv_get = admin_client.get("/api/admin/settings")
            assert srv_get.status_code == 200
            srv_data = srv_get.json()
            assert srv_data["values"]["pool.llm"] == 18
            assert srv_data["values"]["stt.server_url"] == "http://127.0.0.1:9766"

            srv_put = admin_client.put(
                "/api/admin/settings",
                json={"values": {"pool.llm": 24, "prepare.video_fps": 2.5}},
            )
            assert srv_put.status_code == 200
            assert srv_put.json()["values"]["pool.llm"] == 24
            assert srv_put.json()["values"]["prepare.video_fps"] == 2.5
            llm_pool = next(p for p in rt.scheduler.list_pools() if p["id"] == "llm")
            assert llm_pool["limit"] == 24

            embedding_key = "learning.embedding_api_key"
            for key in ("test-embedding-key", ""):
                saved = admin_client.put(
                    "/api/admin/settings", json={"values": {embedding_key: key}}
                )
                assert saved.status_code == 200
                assert (
                    admin_client.get("/api/admin/settings").json()["values"][
                        embedding_key
                    ]
                    == key
                )
                assert (
                    embedding_key
                    not in stu_client.get("/api/settings").json()["values"]
                )

            # Platform LLM loaded from config.yaml (models.sjtu.edu.cn)
            pllm = admin_client.get("/api/admin/platform-llm").json()
            assert pllm["providers"][0]["id"] == "platform"
            assert (
                pllm["providers"][0]["baseUrl"] == "https://models.sjtu.edu.cn/api/v1"
            )
            assert pllm["selectors"]["board_recognition"] == "@default:off"
            assert pllm["api_key"] == "sk-sjtu-platform-test"
            for key in ("test-replacement", ""):
                result = admin_client.put(
                    "/api/admin/platform-llm", json={"api_key": key}
                )
                assert result.status_code == 200
                assert (
                    admin_client.get("/api/admin/platform-llm").json()["api_key"] == key
                )
            assert pllm["selectors"]["default"] == "platform/qwen"
            saved_cfg = load_config(config_file=cfg_file)
            assert saved_cfg.server_settings["pool.llm"] == 24
            assert saved_cfg.platform_llm["api_key"] == ""
            assert saved_cfg.platform_llm["roles"] == {
                "default": pllm["selectors"]["default"]
            }
    finally:
        rt.stop()


def test_role_matrix(tmp_path):
    from copy import deepcopy

    from plugins.notes import NotesPlugin
    from plugins.reader import ReaderPlugin
    from plugins.settings import SettingsPlugin
    from plugins.telemetry import TelemetryPlugin
    from tests.support import FakeLLM
    from tests.test_integration import AgentFixture

    path = tmp_path / "config.yaml"

    def build():
        cfg = load_config(config_file=path, data_dir=tmp_path / "data")
        return build_runtime(
            cfg,
            llm=FakeLLM(),
            plugins=[
                SettingsPlugin(),
                TelemetryPlugin(),
                AgentFixture(),
                ReaderPlugin(),
                NotesPlugin(),
            ],
        )

    rt = build()
    app = create_app(rt)

    @app.get("/api/unbound")
    def unbound():
        return True

    with (
        TestClient(app, base_url="https://testserver") as manager,
        TestClient(app, base_url="https://testserver") as member,
    ):
        seed_authenticated_client(rt, manager, user_id="boss", roles={"root"})
        uid = seed_authenticated_client(
            rt, member, user_id="student", canvas_user_id="10002"
        )
        assert manager.get("/api/unbound").status_code == 403
        endpoint = "/api/admin/users/" + uid
        matrix = "/api/admin/roles"
        assert member.get(endpoint + "/permissions").status_code == 403
        assert manager.get("/api/admin/users/missing/permissions").status_code == 404
        before = manager.get(matrix).json()["roles"]
        after = deepcopy(before)
        after["auditor"] = dict.fromkeys(before["root"], "inherit")
        after["auditor"]["notes.generate"] = "deny"
        body = {"before": before, "roles": after}
        assert manager.put(matrix, json=body).status_code == 200
        assert manager.put(matrix, json=body).status_code == 409

        def assign(old, new):
            return manager.put(endpoint + "/roles", json={"before": old, "roles": new})

        roles = ["root", "user", "auditor"]
        assert assign(["user"], roles).status_code == 200
        assert assign(["user"], []).status_code == 409

        def explain(key):
            rows = manager.get(endpoint + "/permissions").json()["permissions"]
            row = next(r for r in rows if r["name"] == key)
            return row["allowed"], row["allowed_by"], row["denied_by"]

        assert explain("notes.generate") == (False, ["root", "user"], ["auditor"])
        assert member.post("/api/notes/demo/generate", json={}).status_code == 403
        assert not rt.scheduler.user_snapshot(uid).phases
        changed = deepcopy(after)
        changed["auditor"]["notes.generate"] = "inherit"
        changed["disable"]["account.login"] = "inherit"
        assert (
            manager.put(matrix, json={"before": after, "roles": changed}).status_code
            == 200
        )
        assert explain("notes.generate") == (True, ["root", "user"], [])
        assert assign(roles, ["auditor"]).status_code == 200
        assert explain("notes.generate") == (False, [], [])
        assert assign(["auditor"], ["disable", "root"]).status_code == 200
        assert member.get("/api/auth/me").json()["permissions"] == ["account.login"]
        assert member.get("/api/bootstrap").json()["credits"] is None
        assert member.get("/api/quota").status_code == 403
        assert member.get("/api/auth/me").status_code == 200
        assert assign(["disable", "root"], []).status_code == 200
        assert explain("account.login") == (False, [], [])
        assert member.get("/api/auth/me").status_code == 403
        telemetry = "/api/admin/telemetry"
        data = manager.get(telemetry).json()
        data.update(
            service_name="unit", headers={"x-id": "demo"}, export_interval_seconds=9
        )
        assert manager.put(telemetry, json=data).json() == data
        assert rt.services.require("telemetry").config().service_name == "unit"
        assert not (rt.data_dir / "users" / "default").exists()
    restarted = build()
    with TestClient(create_app(restarted), base_url="https://testserver") as client:
        seed_authenticated_client(restarted, client, user_id="boss")
        assert client.get(matrix).json()["roles"] == changed
        assert client.get(telemetry).json() == data
