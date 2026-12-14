from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from config import load_config
from core.auth import CanvasIdentity
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins


def test_config_yaml_server_panel_scope_separation_and_platform_llm(
    tmp_path: Path,
) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        f"""
server:
  data_dir: "{tmp_path / "data"}"
  enable_stt: true
  enable_vlm: false
  enable_notes: false
  enable_semester: false
  enable_input: true
admin:
  username: "srvadmin"
  password: "strong-admin-password"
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

            # Unauthenticated admin check returns authenticated=False
            assert admin_client.get("/api/admin/auth/me").json() == {
                "authenticated": False,
                "username": None,
            }

            # Independent admin login
            wrong = admin_client.post(
                "/api/admin/auth/login",
                json={"username": "srvadmin", "password": "wrong"},
            )
            assert wrong.status_code == 401
            ok = admin_client.post(
                "/api/admin/auth/login",
                json={"username": "srvadmin", "password": "strong-admin-password"},
            )
            assert ok.status_code == 200
            assert ok.json() == {"ok": True, "username": "srvadmin"}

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
            assert pllm["provider_id"] == "platform"
            assert pllm["base_url"] == "https://models.sjtu.edu.cn/api/v1"
            assert pllm["api_key"] == "sk-sjtu-platform-test"
            for key in ("test-replacement", ""):
                result = admin_client.put(
                    "/api/admin/platform-llm", json={"api_key": key}
                )
                assert result.status_code == 200
                assert (
                    admin_client.get("/api/admin/platform-llm").json()["api_key"] == key
                )
            assert pllm["roles"]["default"] == "platform/qwen"
    finally:
        rt.stop()
