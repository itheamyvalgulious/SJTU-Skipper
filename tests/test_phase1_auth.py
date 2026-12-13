from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from api.server import create_app
from config import AppConfig
from core.auth import (
    SESSION_COOKIE_NAME,
    CanvasIdentity,
    MasterKeyError,
    verify_canvas_token_http,
)
from core.runtime import build_runtime

TEST_MASTER_KEY = "phase1-test-master-secret-key-32bytes!"


def _verifier(token: str, _base_url: str) -> CanvasIdentity:
    mapping = {
        "canvas-tok-alice-secret": CanvasIdentity(
            canvas_user_id="10001",
            login_id="alice",
            display_name="Alice Zhang",
            email="alice@sjtu.edu.cn",
        ),
        "canvas-tok-bob-secret": CanvasIdentity(
            canvas_user_id="10002",
            login_id="bob",
            display_name="Bob Li",
            email="bob@sjtu.edu.cn",
        ),
    }
    if token not in mapping:
        from core.auth import AuthError

        raise AuthError("Canvas Token 无效或已过期。", status_code=401)
    return mapping[token]


def test_startup_rejects_missing_master_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SKIPPER_MASTER_KEY", raising=False)
    monkeypatch.delenv("LECTURE_AGENT_MASTER_KEY", raising=False)
    cfg = AppConfig(data_dir=tmp_path, master_key="")
    runtime = build_runtime(cfg, plugins=[])
    try:
        with pytest.raises(MasterKeyError):
            create_app(runtime)
    finally:
        runtime.stop()


def test_unauthenticated_api_and_ws_return_401(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY)
    runtime = build_runtime(cfg, plugins=[], canvas_verifier=_verifier)
    app = create_app(runtime)
    with TestClient(app, base_url="https://testserver") as client:
        # Public health check stays accessible
        assert client.get("/api/health").status_code == 200

        # Protected API routes return 401
        for method, path in (
            ("GET", "/api/bootstrap"),
            ("GET", "/api/auth/me"),
            ("GET", "/api/quota"),
            ("GET", "/api/settings"),
            ("GET", "/api/scheduler/state"),
            ("GET", "/api/input/tree"),
            ("GET", "/api/admin/users"),
        ):
            resp = client.request(method, path)
            assert resp.status_code == 401, (
                f"{method} {path} returned {resp.status_code}"
            )

        # Unauthenticated WebSocket handshake returns 401 denial
        with (
            pytest.raises(WebSocketDenialResponse) as exc_info,
            client.websocket_connect("wss://testserver/ws"),
        ):
            pass
        assert exc_info.value.status_code == 401


def test_canvas_login_cookie_encrypted_storage_initial_credits_and_logout(
    tmp_path: Path,
) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
        cookie_secure=True,
        initial_stt_credits=36000,
        initial_llm_credits=500000,
    )
    runtime = build_runtime(cfg, plugins=[], canvas_verifier=_verifier)
    app = create_app(runtime)

    raw_canvas_token = "canvas-tok-alice-secret"
    with TestClient(app, base_url="https://testserver") as client:
        bad = client.post("/api/auth/login", json={"canvas_token": "wrong-token"})
        assert bad.status_code == 401

        resp = client.post("/api/auth/login", json={"canvas_token": raw_canvas_token})
        assert resp.status_code == 200
        set_cookie = resp.headers.get("set-cookie", "")
        assert SESSION_COOKIE_NAME in set_cookie
        assert "HttpOnly" in set_cookie
        assert "Secure" in set_cookie
        assert "SameSite=lax" in set_cookie

        body = resp.json()
        assert body["ok"] is True
        assert body["user"]["canvas_user_id"] == "10001"
        assert body["user"]["login_id"] == "alice"
        assert body["credits"] == {"stt": 36000, "llm": 500000}
        uid = body["user"]["id"]

        # Raw session token and raw Canvas token MUST NOT appear in plaintext in SQLite
        raw_session_cookie = client.cookies.get(SESSION_COOKIE_NAME)
        assert raw_session_cookie
        db_bytes = (tmp_path / "central.sqlite3").read_bytes()
        wal_path = tmp_path / "central.sqlite3-wal"
        wal_bytes = wal_path.read_bytes() if wal_path.exists() else b""
        combined_disk = db_bytes + wal_bytes
        assert raw_canvas_token.encode("utf-8") not in combined_disk
        assert raw_session_cookie.encode("utf-8") not in combined_disk

        # Verify SQLite schema & encrypted ciphertext format directly
        with sqlite3.connect(tmp_path / "central.sqlite3") as conn:
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert journal_mode.lower() == "wal"
            secret_row = conn.execute(
                "SELECT encrypted_canvas_token FROM user_secrets WHERE user_id = ?",
                (uid,),
            ).fetchone()
            assert secret_row is not None
            assert secret_row[0].startswith("enc:v1:")
            assert raw_canvas_token not in secret_row[0]

            ledger_rows = conn.execute(
                "SELECT bucket, delta, reason FROM credit_ledger WHERE user_id = ? ORDER BY bucket",
                (uid,),
            ).fetchall()
            assert ledger_rows == [
                ("llm", 500000, "initial_grant"),
                ("stt", 36000, "initial_grant"),
            ]

        # Decryption through AuthService yields exact original Canvas token
        assert (
            runtime.require_auth().get_decrypted_canvas_token(uid) == raw_canvas_token
        )

        # Authenticated endpoints and WebSocket succeed
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["id"] == uid

        with client.websocket_connect("wss://testserver/ws") as ws:
            first = ws.receive_json()
            second = ws.receive_json()
            assert first["type"] == "scheduler.updated"
            assert second == {
                "type": "quota.updated",
                "payload": {"credits": {"stt": 36000, "llm": 500000}},
            }

        # Logout invalidates server-side session
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401


def test_login_ip_rate_limiting_and_scope_403(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY)
    runtime = build_runtime(cfg, plugins=[], canvas_verifier=_verifier)
    runtime.start()
    auth = runtime.require_auth()
    auth.rate_limiter.max_attempts = 3
    app = create_app(runtime)

    with TestClient(app, base_url="https://testserver") as alice_client:
        alice = alice_client.post(
            "/api/auth/login",
            json={"canvas_token": "canvas-tok-alice-secret"},
            headers={"X-Forwarded-For": "10.0.0.1"},
        ).json()["user"]
        runtime.central_db.register_scope(alice["id"], "class", "private-cls-alice")

        # Non-admin accessing admin API returns 403
        assert alice_client.get("/api/admin/users").status_code == 403

    with TestClient(app, base_url="https://testserver") as bob_client:
        bob_resp = bob_client.post(
            "/api/auth/login",
            json={"canvas_token": "canvas-tok-bob-secret"},
            headers={"X-Forwarded-For": "10.0.0.2"},
        )
        assert bob_resp.status_code == 200
        # Bob accessing Alice's owned class returns 403 Forbidden
        forbidden = bob_client.get(
            "/api/files/private-cls-alice/note/note_knowledge.md"
        )
        assert forbidden.status_code == 403

    # Exceeding login rate limit from one IP returns 429
    with TestClient(app, base_url="https://testserver") as attacker:
        for _ in range(3):
            r = attacker.post(
                "/api/auth/login",
                json={"canvas_token": "bad"},
                headers={"X-Forwarded-For": "10.9.9.9"},
            )
            assert r.status_code == 401
        blocked = attacker.post(
            "/api/auth/login",
            json={"canvas_token": "canvas-tok-alice-secret"},
            headers={"X-Forwarded-For": "10.9.9.9"},
        )
        assert blocked.status_code == 429
    runtime.stop()


def test_verify_canvas_token_http_calls_users_self() -> None:
    seen: dict[str, str] = {}

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen["path"] = req.url.path
        seen["auth"] = req.headers.get("authorization", "")
        if seen["auth"] != "Bearer valid-sjtu-token":
            return httpx2.Response(
                401, json={"errors": [{"message": "Invalid access token"}]}
            )
        return httpx2.Response(
            200,
            json={
                "id": 98765,
                "name": "张三",
                "login_id": "523030910001",
                "primary_email": "zhangsan@sjtu.edu.cn",
            },
        )

    transport = httpx2.MockTransport(handler)
    identity = verify_canvas_token_http(
        "valid-sjtu-token", "https://oc.sjtu.edu.cn", transport=transport
    )
    assert seen["path"] == "/api/v1/users/self"
    assert identity.canvas_user_id == "98765"
    assert identity.login_id == "523030910001"
    assert identity.display_name == "张三"
