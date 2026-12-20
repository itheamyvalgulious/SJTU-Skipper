from __future__ import annotations

import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.runtime import build_runtime
from plugins.agent.plugin import AgentPlugin
from plugins.llm_core.plugin import LLMPlugin
from plugins.settings import SettingsPlugin
from plugins.telemetry import TelemetryPlugin
from tests.support import seed_authenticated_client


def _start_mock_openai_server():
    """Spin up a lightweight local OpenAI-compatible HTTP server recording auth headers and streaming replies."""
    requests_log: list[dict[str, str]] = []
    hold_alice = threading.Event()
    alice_entered = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8", "replace")
            auth_hdr = self.headers.get("Authorization", "")
            route = self.path
            requests_log.append({"path": route, "auth": auth_hdr, "body": raw_body})
            if "HOLD_ALICE_SESSION" in raw_body:
                alice_entered.set()
                hold_alice.wait(5.0)
            reply_tag = (
                "ALICE_BYOK_OK"
                if "alice-secret-key" in auth_hdr
                else ("BOB_BYOK_OK" if "bob-secret-key" in auth_hdr else "UNKNOWN_KEY")
            )
            import json

            if '"stream":true' in raw_body.replace(" ", ""):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunk1 = {
                    "id": "chatcmpl-1",
                    "object": "chat.completion.chunk",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": reply_tag},
                            "finish_reason": None,
                        }
                    ],
                }
                chunk2 = {
                    "id": "chatcmpl-1",
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": 15,
                        "completion_tokens": 5,
                        "total_tokens": 20,
                    },
                }
                self.wfile.write(f"data: {json.dumps(chunk1)}\n\n".encode())
                self.wfile.write(f"data: {json.dumps(chunk2)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                payload = json.dumps(
                    {
                        "id": "chatcmpl-1",
                        "object": "chat.completion",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": reply_tag},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 15,
                            "completion_tokens": 5,
                            "total_tokens": 20,
                        },
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    return server, base_url, requests_log, alice_entered, hold_alice


def test_byok_isolation_during_reconfiguration(tmp_path: Path) -> None:
    server, base_url, _, alice_entered, hold_alice = _start_mock_openai_server()
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        initial_llm_credits=1000,
    )
    rt = build_runtime(
        cfg,
        plugins=[SettingsPlugin(), TelemetryPlugin(), LLMPlugin(), AgentPlugin()],
    )
    rt.start()
    try:
        app = create_app(rt)
        with TestClient(app) as alice:
            bob = TestClient(app)
            uid_a = seed_authenticated_client(
                rt, alice, user_id="u-alice", canvas_user_id="70001", login_id="alice"
            )
            uid_b = seed_authenticated_client(
                rt, bob, user_id="u-bob", canvas_user_id="70002", login_id="bob"
            )

            for uid in (uid_a, uid_b):
                rt.services.require("settings").store_for(uid).set(
                    "llm.use_personal", True
                )
            for client, model_id, api_key in (
                (alice, "alice-model", "alice-secret-key"),
                (bob, "bob-model", "bob-secret-key"),
            ):
                resp = client.put(
                    "/api/llm/configuration",
                    json={
                        "models": {
                            "providers": {
                                "sjtu": {
                                    "baseUrl": base_url,
                                    "api": "openai-completions",
                                    "auth": "apiKey",
                                    "apiKey": "",
                                    "models": [
                                        {
                                            "id": model_id,
                                            "input": ["text", "image"],
                                            "contextWindow": 64000,
                                            "maxTokens": 4096,
                                        }
                                    ],
                                }
                            }
                        },
                        "roles": {
                            "default": f"sjtu/{model_id}",
                            "compaction": "@default",
                        },
                    },
                )
                assert resp.status_code == 200, resp.text
                cred_resp = client.post(
                    "/api/llm/credentials",
                    json={"provider": "sjtu", "api_key": api_key},
                )
                assert cred_resp.status_code == 200

            # 1. Verify data/agent/runtime/ permissions (0700) and merged models.yml + credentials.db
            runtime_dir = tmp_path / "runtime"
            assert runtime_dir.is_dir()
            assert not (tmp_path / "users" / "default").exists()
            assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o700
            models_yml = (runtime_dir / "models.yml").read_text("utf-8")
            assert "uu-alice_sjtu:" in models_yml
            assert "uu-bob_sjtu:" in models_yml
            assert (runtime_dir / "credentials.db").is_file()

            # 2. Verify catalog isolation: Alice only sees her "sjtu" (alice-model), Bob only sees his "sjtu" (bob-model)
            cat_a = alice.get("/api/llm/catalog").json()
            cat_b = bob.get("/api/llm/catalog").json()
            assert [p["id"] for p in cat_a["providers"]] == ["sjtu"]
            assert [m["id"] for m in cat_a["providers"][0]["models"]] == ["alice-model"]
            assert cat_a["providers"][0]["configured"] is True
            assert [p["id"] for p in cat_b["providers"]] == ["sjtu"]
            assert [m["id"] for m in cat_b["providers"][0]["models"]] == ["bob-model"]
            assert "uu-bob_sjtu" not in str(cat_a)
            assert "uu-alice_sjtu" not in str(cat_b)

            # 3. Cross-user namespace interception -> 403 Forbidden
            assert (
                bob.post(
                    "/api/llm/credentials",
                    json={"provider": "uu-alice_sjtu", "api_key": "steal"},
                ).status_code
                == 403
            )
            assert bob.delete("/api/llm/credentials/uu-alice_sjtu").status_code == 403
            assert (
                bob.put(
                    "/api/llm/roles",
                    json={"role": "default", "selector": "uu-alice_sjtu/alice-model"},
                ).status_code
                == 403
            )
            assert bob.delete("/api/llm/providers/uu-alice_sjtu").status_code == 403

            # 4. Illegal provider ID ('/'), BYOK oauth, and BYOK remote auto-discovery rejection -> 400
            assert (
                alice.post(
                    "/api/llm/providers",
                    json={
                        "id": "bad/name",
                        "base_url": base_url,
                        "api": "openai-completions",
                        "auth": "apiKey",
                    },
                ).status_code
                == 400
            )
            assert (
                alice.post(
                    "/api/llm/providers",
                    json={
                        "id": "fake-oauth",
                        "base_url": base_url,
                        "api": "openai-completions",
                        "auth": "oauth",
                    },
                ).status_code
                == 400
            )
            # BYOK provider without explicit models (auto-discovery disabled) -> 400
            assert (
                alice.post(
                    "/api/llm/providers",
                    json={
                        "id": "empty-byok",
                        "base_url": base_url,
                        "api": "openai-completions",
                        "auth": "apiKey",
                    },
                ).status_code
                == 400
            )
            assert (
                alice.post("/api/llm/discover", json={"provider": "sjtu"}).status_code
                == 400
            )

            # 5. Live execution + in-flight session preservation while Bob updates his BYOK config + BYOK quota exemption!
            from core.agent_types import IPCMethod
            from core.context import user_context

            agent_svc = rt.services.require("agent")
            llm_svc = rt.services.require("llm")
            alice_result_holder: list[str] = []

            def run_alice_inflight():
                with user_context(uid_a):
                    sess = agent_svc.create_session(
                        "alice-inflight",
                        tools=[],
                        system_prompt="Reply concisely.",
                    )
                    try:
                        res = agent_svc.run(sess.id, "HOLD_ALICE_SESSION please")
                        alice_result_holder.append(res.final_message)
                    finally:
                        agent_svc.close(sess.id)

            worker = threading.Thread(target=run_alice_inflight)
            worker.start()
            assert alice_entered.wait(5.0), (
                "Alice's in-flight session did not hit mock server"
            )

            # While Alice's session is mid-flight, Bob reconfigures his BYOK models AND runs a GENERATE call!
            bob_update = bob.put(
                "/api/llm/models",
                json={
                    "provider": "sjtu",
                    "models": [
                        {
                            "id": "bob-model",
                            "input": ["text", "image"],
                            "contextWindow": 128000,
                            "maxTokens": 8192,
                        }
                    ],
                },
            )
            assert bob_update.status_code == 200
            with user_context(uid_b):
                bob_gen = llm_svc.call(
                    IPCMethod.GENERATE,
                    role="default",
                    messages=[{"role": "user", "content": "Hello from Bob"}],
                )
            assert bob_gen["content"] == "BOB_BYOK_OK"

            # Release Alice's held request; her in-flight session completes cleanly!
            hold_alice.set()
            worker.join(5.0)
            assert not worker.is_alive()
            assert alice_result_holder == ["ALICE_BYOK_OK"]

            # 6. Verify BYOK calls deducted ZERO credits from Alice's and Bob's `llm` buckets!
            assert rt.quota.get_balance("llm", uid_a) == 1000
            assert rt.quota.get_balance("llm", uid_b) == 1000
    finally:
        hold_alice.set()
        rt.stop()
        server.shutdown()
