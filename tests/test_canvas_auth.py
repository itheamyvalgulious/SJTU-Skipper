from __future__ import annotations

import stat
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwe import JWERegistry
from sqlalchemy import inspect
from starlette.testclient import WebSocketDenialResponse

from api.server import create_app
from config import AppConfig
from core.auth import (
    SESSION_COOKIE_NAME,
    CanvasIdentity,
    verify_canvas_token_http,
)
from core.db.sqlite import create_sqlite_engine
from core.runtime import Runtime, build_runtime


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


def _login(client: TestClient, name: str = "alice") -> dict[str, Any]:
    response = client.post(
        "/api/auth/login", json={"canvas_token": f"canvas-tok-{name}-secret"}
    )
    assert response.status_code == 200
    return response.json()


@contextmanager
def _devices(cfg: AppConfig) -> Generator[tuple[Runtime, TestClient, TestClient]]:
    runtime = build_runtime(cfg, plugins=[], canvas_verifier=_verifier)
    app = create_app(runtime)
    # Only the first client manages the shared application's lifespan.
    with (
        TestClient(app, base_url="https://testserver") as first,
        closing(TestClient(app, base_url="https://testserver")) as second,
    ):
        yield runtime, first, second


def test_instance_identity(tmp_path: Path) -> None:
    with _devices(AppConfig(data_dir=tmp_path)) as (runtime, a, b):

        def login(client, url):
            response = client.post(
                "/api/auth/login",
                json={
                    "canvas_token": "canvas-tok-alice-secret",
                    "canvas_base_url": url,
                },
            )
            assert response.status_code == 200
            return response.json()["user"]

        db = runtime.central_db
        first = login(a, "https://a.test/")["id"]
        db.set_user_roles(first, {"root"})
        db.register_scope(first, "class", "private")
        other = login(b, "https://b.test")
        assert other["id"] != first
        assert other["roles"] == ["user"]
        assert not db.owns_scope(other["id"], "class", "private")
        assert db.find_user(other["canvas_user_id"]) is None
        assert login(a, "https://a.test")["id"] == first
        assert b.get("/api/auth/me").json()["user"]["id"] == other["id"]


def _assert_ws_denied(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDenialResponse) as exc_info,
        client.websocket_connect("wss://testserver/ws"),
    ):
        pass
    assert exc_info.value.status_code == 401


def _assert_ws_updates(client: TestClient, credits: dict[str, int]) -> None:
    with client.websocket_connect("wss://testserver/ws") as ws:
        assert ws.receive_json()["type"] == "scheduler.updated"
        assert ws.receive_json() == {
            "type": "quota.updated",
            "payload": {"credits": credits},
        }


def test_api_and_ws_require_login(tmp_path: Path) -> None:
    cfg = AppConfig(data_dir=tmp_path)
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

        _assert_ws_denied(client)


def test_canvas_login_and_logout(tmp_path: Path) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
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

        resp = client.post(
            "/api/auth/login",
            json={
                "canvas_token": raw_canvas_token,
                "canvas_base_url": "https://canvas.test/",
            },
        )
        assert resp.status_code == 200
        set_cookie = resp.headers.get("set-cookie", "")
        assert SESSION_COOKIE_NAME in set_cookie
        assert "HttpOnly" in set_cookie
        assert "Secure" in set_cookie
        assert "SameSite=lax" in set_cookie
        assert "Path=/" in set_cookie

        body = resp.json()
        assert body["ok"] is True
        assert body["user"]["canvas_user_id"] == "10001"
        assert body["user"]["login_id"] == "alice"
        assert body["credits"] == {"stt": 36000, "llm": 500000}
        uid = body["user"]["id"]

        raw_session_cookie = client.cookies.get(SESSION_COOKIE_NAME)
        assert raw_session_cookie
        assert raw_session_cookie not in resp.text
        assert raw_canvas_token not in resp.text
        db_path = cfg.central_db_path
        db_bytes = db_path.read_bytes()
        # SQLite uses file format version 2 for both writes and reads in WAL mode.
        assert db_bytes[18:20] == b"\x02\x02"
        assert raw_session_cookie.encode() not in db_bytes
        wal_path = db_path.with_name(db_path.name + "-wal")
        if wal_path.exists():
            assert raw_session_cookie.encode() not in wal_path.read_bytes()
        with create_sqlite_engine(db_path).connect() as conn:
            assert not inspect(conn).has_table("auth_sessions")

        assert runtime.central_db.get_canvas_credentials(uid) == (
            "https://canvas.test",
            raw_canvas_token,
        )
        assert sorted(
            (entry["bucket"], entry["delta"], entry["reason"])
            for entry in runtime.central_db.list_ledger(uid)
        ) == [
            ("llm", 500000, "initial_grant"),
            ("stt", 36000, "initial_grant"),
        ]

        # Authenticated endpoints and WebSocket succeed
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["id"] == uid

        _assert_ws_updates(client, body["credits"])

        # Logout clears only this device's cookie and remains public.
        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert SESSION_COOKIE_NAME not in client.cookies
        assert client.get("/api/auth/me").status_code == 401
        assert client.post("/api/auth/logout").status_code == 200


def test_independent_device_logins(tmp_path: Path) -> None:
    with _devices(AppConfig(data_dir=tmp_path)) as (runtime, first, second):
        login = _login(first)
        uid = login["user"]["id"]
        ledger = runtime.central_db.list_ledger(uid)
        assert _login(second)["user"]["id"] == uid
        assert first.cookies[SESSION_COOKIE_NAME] != second.cookies[SESSION_COOKIE_NAME]
        assert runtime.central_db.list_ledger(uid) == ledger
        for client in (first, second):
            me = client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json()["user"]["id"] == uid
            assert me.json()["credits"] == login["credits"]
            _assert_ws_updates(client, login["credits"])

        assert first.post("/api/auth/logout").status_code == 200
        assert first.get("/api/auth/me").status_code == 401
        assert second.get("/api/auth/me").status_code == 200
        _assert_ws_updates(second, login["credits"])


@pytest.mark.parametrize("roles", [set(), {"disable", "root"}])
def test_login_uses_current_permissions(tmp_path: Path, roles: set[str]) -> None:
    with _devices(AppConfig(data_dir=tmp_path)) as (runtime, client, other):
        login = _login(client)
        uid = login["user"]["id"]
        assert login["user"]["roles"] == ["user"]
        assert "admin.panel.open" not in login["permissions"]
        assert client.get("/api/admin/users").status_code == 403
        assert client.get("/api/auth/me").status_code == 200
        runtime.central_db.set_user_roles(uid, {"root"})
        assert client.get("/api/admin/users").status_code == 200
        assert client.post("/api/admin/" + "auth/login").status_code == 404
        assert "admin.panel.open" in client.get("/api/bootstrap").json()["permissions"]
        runtime.central_db.set_user_roles(uid, {"user"})
        assert client.get("/api/admin/users").status_code == 403
        _login(other)
        runtime.central_db.set_user_roles(uid, roles)
        for device in (client, other):
            assert device.get("/api/auth/me").status_code == 403
            assert SESSION_COOKIE_NAME not in device.cookies
            _assert_ws_denied(device)
        denied = client.post(
            "/api/auth/login", json={"canvas_token": "canvas-tok-alice-secret"}
        )
        assert denied.status_code == 403
        assert SESSION_COOKIE_NAME not in client.cookies
        assert runtime.central_db.get_user(uid)["roles"] == sorted(roles)


def test_revoke_connected_user(tmp_path: Path) -> None:
    with _devices(AppConfig(data_dir=tmp_path)) as (runtime, member, manager):
        login = _login(member)
        uid = login["user"]["id"]
        manager_id = _login(manager, "bob")["user"]["id"]
        runtime.central_db.set_user_roles(manager_id, {"root"})
        with member.websocket_connect("wss://testserver/ws") as ws:
            assert ws.receive_json()["type"] == "scheduler.updated"
            assert ws.receive_json()["type"] == "quota.updated"
            response = manager.put(
                f"/api/admin/users/{uid}/roles",
                json={"before": ["user"], "roles": []},
            )
            assert response.status_code == 200
            message = ws.receive()
            assert message["type"] == "websocket.close"
            assert message["code"] == 4403
        assert member.get("/api/quota").status_code == 403
        assert member.get("/api/auth/me").status_code == 401
        assert manager.get("/api/admin/users").status_code == 200


@pytest.mark.parametrize(("configured", "ttl"), [(0.5, 1), (60.5, 60)])
def test_login_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configured: float, ttl: int
) -> None:
    cfg = AppConfig(data_dir=tmp_path, session_ttl_seconds=configured)
    runtime = build_runtime(cfg, plugins=[], canvas_verifier=_verifier)
    with TestClient(create_app(runtime), base_url="https://testserver") as client:
        now = int(time.time())
        monkeypatch.setattr(time, "time", lambda: now)
        response = client.post(
            "/api/auth/login", json={"canvas_token": "canvas-tok-alice-secret"}
        )
        assert response.status_code == 200
        assert f"Max-Age={ttl};" in response.headers["set-cookie"]
        raw = client.cookies[SESSION_COOKIE_NAME]
        token = jwt.decode(
            raw,
            runtime.auth._token_key,
            registry=JWERegistry(algorithms=["dir", "A256GCM"]),
        )
        assert token.header == {"alg": "dir", "enc": "A256GCM", "typ": "JWT"}
        assert token.claims == {"sub": response.json()["user"]["id"], "exp": now + ttl}

        # Keep sending the cookie so the server, not the cookie jar, enforces expiry.
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE_NAME, raw)
        now += ttl - 1
        assert client.get("/api/auth/me").status_code == 200
        now += 1
        assert client.get("/api/auth/me").status_code == 401
        _assert_ws_denied(client)


def test_restart_preserves_logins_until_key_rotated(tmp_path: Path) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        initial_stt_credits=100,
    )
    with _devices(cfg) as (runtime, first, second):
        assert cfg.session_key_path.is_file()
        assert stat.S_IMODE(cfg.session_key_path.stat().st_mode) == 0o600
        uid = _login(first)["user"]["id"]
        assert _login(second)["user"]["id"] == uid
        cookies = (
            first.cookies[SESSION_COOKIE_NAME],
            second.cookies[SESSION_COOKIE_NAME],
        )
        db = runtime.central_db
        db.set_user_roles(uid, {"root", "user"})
        db.register_scope(uid, "class", "demo")
        db.adjust_credits(uid, "stt", -17, reason="usage")
        credits = db.get_balances(uid)
        for client in (first, second):
            assert client.get("/api/auth/me").status_code == 200

    # Normal restart preserves the JWE key and keeps existing cookies logged in.
    with _devices(cfg) as (restarted, first, second):
        for client, cookie in zip((first, second), cookies, strict=True):
            client.cookies.set(SESSION_COOKIE_NAME, cookie)
            me = client.get("/api/auth/me")
            assert me.status_code == 200
            body = me.json()
            assert body["user"]["id"] == uid
            assert body["credits"] == credits
            assert body["user"]["roles"] == ["root", "user"]
            assert client.get("/api/admin/users").status_code == 200
            _assert_ws_updates(client, credits)
        assert restarted.central_db.owns_scope(uid, "class", "demo")

    # Deleting the persisted session key rotates it and invalidates old cookies.
    cfg.session_key_path.unlink()
    with _devices(cfg) as (rotated, first, second):
        assert cfg.session_key_path.is_file()
        assert stat.S_IMODE(cfg.session_key_path.stat().st_mode) == 0o600
        for client, cookie in zip((first, second), cookies, strict=True):
            client.cookies.set(SESSION_COOKIE_NAME, cookie)
            assert client.get("/api/auth/me").status_code == 401
            _assert_ws_denied(client)
            client.cookies.clear()
            login = _login(client)
            assert login["user"]["id"] == uid
            assert login["credits"] == credits
            assert login["user"]["roles"] == ["root", "user"]
        rotated_cookies = (
            first.cookies[SESSION_COOKIE_NAME],
            second.cookies[SESSION_COOKIE_NAME],
        )

    # Corrupted key file on disk recovers cleanly by regenerating a valid key.
    cfg.session_key_path.write_text("not-valid-jwk", encoding="utf-8")
    with _devices(cfg) as (_recovered, first, _second):
        assert stat.S_IMODE(cfg.session_key_path.stat().st_mode) == 0o600
        first.cookies.set(SESSION_COOKIE_NAME, rotated_cookies[0])
        assert first.get("/api/auth/me").status_code == 401
        first.cookies.clear()
        assert _login(first)["user"]["id"] == uid


def test_canvas_token_verification() -> None:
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
