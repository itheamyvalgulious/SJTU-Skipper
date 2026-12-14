from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.auth import SESSION_COOKIE_NAME, CanvasIdentity, SmtpConfig, build_smtp_sender
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from plugins.input.plugin import InputPlugin


def _make_email_app(
    tmp_path: Path,
    *,
    sent_messages: list[tuple[str, str, str]] | None = None,
    enable_plugins: bool = False,
) -> tuple[TestClient, object]:
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        enable_stt=False,
        enable_vlm=False,
        enable_notes=False,
        enable_semester=False,
        enable_input=enable_plugins,
    )
    plugins = builtin_plugins(cfg) if enable_plugins else []

    def _sender(to_email: str, subject: str, body: str) -> None:
        if sent_messages is not None:
            sent_messages.append((to_email, subject, body))

    rt = build_runtime(cfg, plugins=plugins, email_sender=_sender)
    if enable_plugins:
        rt.start()
    app = create_app(rt)
    return TestClient(app, base_url="https://testserver"), rt


def _extract_code(body: str) -> str:
    for token in body.replace("：", " ").split():
        if token.isdigit() and len(token) == 6:
            return token
    raise AssertionError(f"6-digit code not found in body: {body!r}")


def test_email_domain_validation_and_code_login_flow(tmp_path: Path) -> None:
    sent: list[tuple[str, str, str]] = []
    client, rt = _make_email_app(tmp_path, sent_messages=sent)
    try:
        with client:
            bad_domain = client.post(
                "/api/auth/email/send-code",
                json={"email": "student@gmail.com"},
            )
            assert bad_domain.status_code == 400
            assert "@sjtu.edu.cn" in bad_domain.json()["detail"]

            ok_send = client.post(
                "/api/auth/email/send-code",
                json={"email": "  Alice.Zhang@SJTU.EDU.CN "},
            )
            assert ok_send.status_code == 200
            assert ok_send.json()["email"] == "alice.zhang@sjtu.edu.cn"
            assert len(sent) == 1
            code = _extract_code(sent[0][2])

            # Cooldown rejects immediate resend
            cooldown_resp = client.post(
                "/api/auth/email/send-code",
                json={"email": "alice.zhang@sjtu.edu.cn"},
            )
            assert cooldown_resp.status_code == 429

            # Wrong code fails with 401
            wrong_login = client.post(
                "/api/auth/email/login",
                json={
                    "email": "alice.zhang@sjtu.edu.cn",
                    "code": "000000" if code != "000000" else "111111",
                },
            )
            assert wrong_login.status_code == 401

            # Correct code succeeds and sets HttpOnly session cookie
            login_resp = client.post(
                "/api/auth/email/login",
                json={"email": "alice.zhang@sjtu.edu.cn", "code": code},
            )
            assert login_resp.status_code == 200
            body = login_resp.json()
            assert body["ok"] is True
            assert body["user"]["auth_mode"] == "email"
            assert body["user"]["login_id"] == "alice.zhang@sjtu.edu.cn"
            assert body["user"]["display_name"] == "alice.zhang"
            assert body["credits"]["stt"] > 0
            assert body["credits"]["llm"] > 0
            assert SESSION_COOKIE_NAME in login_resp.headers.get("set-cookie", "")

            # Code is single-use: reusing it fails
            reuse_resp = client.post(
                "/api/auth/email/login",
                json={"email": "alice.zhang@sjtu.edu.cn", "code": code},
            )
            assert reuse_resp.status_code == 401

            # Authenticated /api/auth/me reflects email mode
            me = client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json()["user"]["auth_mode"] == "email"
    finally:
        rt.stop()


def test_email_code_attempt_lockout(tmp_path: Path) -> None:
    sent: list[tuple[str, str, str]] = []
    client, rt = _make_email_app(tmp_path, sent_messages=sent)
    try:
        with client:
            assert (
                client.post(
                    "/api/auth/email/send-code",
                    json={"email": "bob@sjtu.edu.cn"},
                ).status_code
                == 200
            )
            real_code = _extract_code(sent[0][2])
            wrong = "999999" if real_code != "999999" else "888888"
            for _ in range(5):
                resp = client.post(
                    "/api/auth/email/login",
                    json={"email": "bob@sjtu.edu.cn", "code": wrong},
                )
                assert resp.status_code == 401
            # Real code is now invalidated after max attempts
            final_resp = client.post(
                "/api/auth/email/login",
                json={"email": "bob@sjtu.edu.cn", "code": real_code},
            )
            assert final_resp.status_code == 401
    finally:
        rt.stop()


def test_smtp_sender_unconfigured_and_dev_mode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from core.auth import AuthError

    strict_sender = build_smtp_sender(SmtpConfig(host="", dev_mode=False))
    with pytest.raises(AuthError) as exc_info:
        strict_sender("u@sjtu.edu.cn", "sub", "123456")
    assert exc_info.value.status_code == 503

    dev_sender = build_smtp_sender(SmtpConfig(host="", dev_mode=True))
    with caplog.at_level(logging.WARNING, logger="lecture_agent.auth"):
        dev_sender("u@sjtu.edu.cn", "sub", "code 654321")
    assert "654321" in caplog.text


def test_email_mode_default_course_upload_manual_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str, str]] = []
    # Avoid invoking ffprobe in background prepare phase during unit test
    monkeypatch.setattr(
        InputPlugin,
        "_recording_metadata",
        lambda self, meta, ctx: meta.update(
            {
                "duration": 5.0,
                "parts": [
                    {
                        "url": meta["sources"][0],
                        "index": 0,
                        "start": 0.0,
                        "end": 5.0,
                        "bit_rate": 2_000_000,
                    }
                ],
            }
        ),
    )
    client, rt = _make_email_app(tmp_path, sent_messages=sent, enable_plugins=True)
    try:
        with client:
            assert (
                client.post(
                    "/api/auth/email/send-code",
                    json={"email": "guest@sjtu.edu.cn"},
                ).status_code
                == 200
            )
            code = _extract_code(sent[0][2])
            login = client.post(
                "/api/auth/email/login",
                json={"email": "guest@sjtu.edu.cn", "code": code},
            )
            assert login.status_code == 200
            uid = login.json()["user"]["id"]
            default_cid = f"default-{uid}"

            # Tree contains the default course with empty children initially
            tree_resp = client.get("/api/input/tree")
            assert tree_resp.status_code == 200
            tree_data = tree_resp.json()
            assert len(tree_data["tree"]) == 1
            default_node = tree_data["tree"][0]
            assert default_node["course_id"] == default_cid
            assert default_node["label"] == "用户guest的课程"
            assert default_node["deletable"] is True
            assert default_node["children"] == []

            # Upload local video -> auto-joins default course
            up_resp = client.post(
                "/api/input/upload",
                data={"title": "微积分第一节", "auto_note": "false"},
                files={"file": ("calc1.mp4", b"fake-mp4-bytes", "video/mp4")},
            )
            assert up_resp.status_code == 200
            up_cid = up_resp.json()["class_id"]

            # Add remote URL -> auto-joins default course
            url_resp = client.post(
                "/api/prepare/manual",
                json={
                    "title": "远程录播课",
                    "source": "https://example.com/lec.mp4",
                    "kind": "recording",
                    "auto_note": False,
                },
            )
            assert url_resp.status_code == 200
            url_cid = url_resp.json()["class_id"]

            # Tree lists both classes inside default course
            tree2 = client.get("/api/input/tree").json()
            assert len(tree2["tree"]) == 1
            child_ids = {child["id"] for child in tree2["tree"][0]["children"]}
            assert {up_cid, url_cid}.issubset(child_ids)

            # Deleting non-default course is forbidden
            del_other = client.delete("/api/input/courses/not-default")
            assert del_other.status_code in (403, 404)

            # Deleting default course removes course and its classes
            del_resp = client.delete(f"/api/input/courses/{default_cid}")
            assert del_resp.status_code == 200
            assert del_resp.json()["ok"] is True
            assert set(del_resp.json()["deleted_classes"]) >= {up_cid, url_cid}

            tree3 = client.get("/api/input/tree").json()
            assert tree3["tree"] == []
            assert tree3["classes"] == []

            # Uploading again recreates the default course
            up2 = client.post(
                "/api/input/upload",
                data={"title": "新课程视频", "auto_note": "false"},
                files={"file": ("new.mp4", b"more-bytes", "video/mp4")},
            )
            assert up2.status_code == 200
            tree4 = client.get("/api/input/tree").json()
            assert len(tree4["tree"]) == 1
            assert tree4["tree"][0]["course_id"] == default_cid
            assert [c["id"] for c in tree4["tree"][0]["children"]] == [
                up2.json()["class_id"]
            ]
    finally:
        rt.stop()


def test_canvas_user_default_course_appears_on_upload_and_remote_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        InputPlugin,
        "_recording_metadata",
        lambda self, meta, ctx: meta.update(
            {
                "duration": 5.0,
                "parts": [
                    {
                        "url": meta["sources"][0],
                        "index": 0,
                        "start": 0.0,
                        "end": 5.0,
                        "bit_rate": 2_000_000,
                    }
                ],
            }
        ),
    )
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        enable_stt=False,
        enable_vlm=False,
        enable_notes=False,
        enable_semester=False,
        enable_input=True,
    )
    rt = build_runtime(
        cfg,
        plugins=builtin_plugins(cfg),
        canvas_verifier=lambda tok, _url: CanvasIdentity(
            canvas_user_id="20001",
            login_id="campus_user",
            display_name="Campus User",
            email="campus@sjtu.edu.cn",
        ),
    )
    rt.start()
    try:
        with TestClient(create_app(rt)) as client:
            resp = client.post("/api/auth/login", json={"canvas_token": "tok"})
            assert resp.status_code == 200
            assert resp.json()["user"]["auth_mode"] == "canvas"
            uid = resp.json()["user"]["id"]
            # Initially empty before any local upload / remote URL
            assert client.get("/api/input/tree").json()["tree"] == []

            up = client.post(
                "/api/input/upload",
                data={"title": "本地补充", "auto_note": "false"},
                files={"file": ("extra.mp4", b"fake-mp4", "video/mp4")},
            )
            assert up.status_code == 200
            url_resp = client.post(
                "/api/prepare/manual",
                json={
                    "title": "远程补充",
                    "source": "https://example.com/remote.mp4",
                    "kind": "recording",
                    "auto_note": False,
                },
            )
            assert url_resp.status_code == 200

            tree = client.get("/api/input/tree").json()["tree"]
            assert len(tree) == 1
            assert tree[0]["course_id"] == f"default-{uid}"
            assert tree[0]["label"] == "用户Campus User的课程"
            assert tree[0]["deletable"] is True
            assert {c["id"] for c in tree[0]["children"]} == {
                up.json()["class_id"],
                url_resp.json()["class_id"],
            }
            del_resp = client.delete(f"/api/input/courses/default-{uid}")
            assert del_resp.status_code == 200
            assert client.get("/api/input/tree").json()["tree"] == []
    finally:
        rt.stop()


def test_malformed_or_legacy_session_cookie_returns_401(tmp_path: Path) -> None:
    client, rt = _make_email_app(tmp_path)
    try:
        assert rt.auth.authenticate_token("legacy-non-jwe-cookie") is None
        assert rt.auth.authenticate_token("a.b.c") is None
        with client:
            resp = client.get(
                "/api/bootstrap",
                cookies={SESSION_COOKIE_NAME: "legacy-non-jwe-cookie"},
            )
            assert resp.status_code == 401
    finally:
        rt.stop()


def test_legacy_users_table_migrates_canvas_base_url(tmp_path: Path) -> None:
    import sqlite3

    from core.db.central import CentralDB

    db_path = tmp_path / "central.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            canvas_user_id TEXT UNIQUE NOT NULL,
            login_id TEXT NOT NULL DEFAULT '',
            display_name TEXT NOT NULL DEFAULT '',
            is_admin INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO users (id, canvas_user_id, login_id, display_name, created_at, updated_at) "
        "VALUES ('1', '550597', 'olduser', 'Old User', 1.0, 1.0)"
    )
    conn.commit()
    conn.close()

    db = CentralDB(db_path)
    try:
        email_user = db.upsert_email_user("alice@sjtu.edu.cn")
        assert email_user["auth_mode"] == "email"
        assert email_user["login_id"] == "alice@sjtu.edu.cn"

        verify_conn = sqlite3.connect(db_path)
        cols = [
            r[1] for r in verify_conn.execute("PRAGMA table_info(users)").fetchall()
        ]
        assert "canvas_base_url" in cols
        assert "auth_mode" in cols
        row = verify_conn.execute(
            "SELECT canvas_base_url, auth_mode FROM users WHERE id = '1'"
        ).fetchone()
        verify_conn.close()
        assert row == ("https://oc.sjtu.edu.cn", "canvas")
    finally:
        db.close()


def test_smtp_sender_custom_from_name_and_subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smtplib

    from config import load_config

    captured: list[object] = []

    class FakeSmtpSsl:
        def __init__(self, host: str, port: int, timeout: float = 15.0) -> None:
            self.host = host
            self.port = port

        def __enter__(self) -> FakeSmtpSsl:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def login(self, user: str, password: str) -> None:
            pass

        def send_message(self, msg: object) -> None:
            captured.append(msg)

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtpSsl)
    sender = build_smtp_sender(
        SmtpConfig(
            host="smtp.qq.com",
            port=465,
            username="bot@qq.com",
            password="secret",
            from_addr="bot@qq.com",
            from_name="SJTU Skipper 助手",
            use_ssl=True,
        )
    )
    sender("stu@sjtu.edu.cn", "自定义验证码标题", "验证码 123456")
    assert len(captured) == 1
    sent_msg = captured[0]
    assert sent_msg["Subject"] == "自定义验证码标题"
    assert "bot@qq.com" in str(sent_msg["From"])
    assert "SJTU Skipper" in str(sent_msg["From"])

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "\n".join(
            [
                "email:",
                '  smtp_from_name: "课程助手"',
                '  subject: "自定义登录主题"',
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(data_dir=tmp_path, config_file=cfg_file)
    assert cfg.smtp_from_name == "课程助手"
    assert cfg.email_subject == "自定义登录主题"

    rt = build_runtime(cfg, plugins=[], email_sender=lambda *_a: None)
    try:
        assert rt.auth.email_subject == "自定义登录主题"
    finally:
        rt.stop()
