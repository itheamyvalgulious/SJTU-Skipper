from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace
from core.settings_spec import SECRET_MASK, SettingsSpec, SettingType
from plugins.builtin import builtin_plugins
from tests.support import TEST_MASTER_KEY, seed_authenticated_client


def test_multi_user_storage_settings_learning_preferences_and_403_isolation(
    tmp_path: Path,
) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
        cookie_secure=False,
    )
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    try:
        settings = rt.services.require("settings")
        settings.register(
            SettingsSpec(
                key="custom.secret_key",
                label="Secret Key",
                type=SettingType.STRING,
                default="",
                group="Custom",
                secret=True,
            )
        )
        app = create_app(rt)
        alice = TestClient(app)
        bob = TestClient(app)
        uid_a = seed_authenticated_client(
            rt,
            alice,
            user_id="u-alice",
            canvas_user_id="20001",
            login_id="alice",
            display_name="Alice",
        )
        uid_b = seed_authenticated_client(
            rt,
            bob,
            user_id="u-bob",
            canvas_user_id="20002",
            login_id="bob",
            display_name="Bob",
        )

        # 1. Per-user settings isolation + secret masking
        r_a = alice.put(
            "/api/settings",
            json={
                "values": {
                    "notes.chunk_seconds": 450,
                    "custom.secret_key": "alice-top-secret",
                }
            },
        )
        assert r_a.status_code == 200
        assert r_a.json()["values"]["notes.chunk_seconds"] == 450
        assert r_a.json()["values"]["custom.secret_key"] == SECRET_MASK

        r_b = bob.get("/api/settings")
        assert r_b.status_code == 200
        assert r_b.json()["values"]["notes.chunk_seconds"] == 600
        assert r_b.json()["values"]["custom.secret_key"] == ""

        # Echoing SECRET_MASK on PUT preserves Alice's real secret on disk
        alice.put(
            "/api/settings",
            json={
                "values": {
                    "notes.chunk_seconds": 480,
                    "custom.secret_key": SECRET_MASK,
                }
            },
        )
        with user_context(uid_a):
            assert settings.get("custom.secret_key") == "alice-top-secret"
        with user_context(uid_b):
            assert settings.get("custom.secret_key") == ""

        # 2. Per-user learning & preference DB isolation
        assert (
            alice.post(
                "/api/learning",
                json={
                    "topic": "Measure Theory",
                    "level": "proficient",
                    "evidence": "A+",
                },
            ).status_code
            == 200
        )
        assert (
            bob.post(
                "/api/learning",
                json={
                    "topic": "Quantum Mechanics",
                    "level": "proficient",
                    "evidence": "Q1",
                },
            ).status_code
            == 200
        )
        assert [x["topic"] for x in alice.get("/api/learning").json()] == [
            "Measure Theory"
        ]
        assert [x["topic"] for x in bob.get("/api/learning").json()] == [
            "Quantum Mechanics"
        ]

        assert (
            alice.post(
                "/api/preferences",
                json={"scope": "notes", "text": "Alice prefers rigorous proofs."},
            ).status_code
            == 200
        )
        assert len(alice.get("/api/preferences").json()["confirmed"]) == 1
        assert len(bob.get("/api/preferences").json()["confirmed"]) == 0

        # 3. Same class_id ("cls-shared") owned by both users never overwrites
        for uid, body_text in (
            (uid_a, "# 讲义知识点笔记\nAlice专属课堂笔记内容\n"),
            (uid_b, "# 讲义知识点笔记\nBob专属课堂笔记内容\n"),
        ):
            rt.central_db.register_scope(uid, "class", "cls-shared")
            ws = PhaseWorkspace(tmp_path, "cls-shared", "note", user_id=uid)
            target = ws.resolve("note_knowledge.md")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body_text, encoding="utf-8")

        doc_a = alice.get(
            "/api/reader/content",
            params={
                "class_id": "cls-shared",
                "source_kind": "published",
                "phase": "note",
                "path": "note_knowledge.md",
            },
        )
        doc_b = bob.get(
            "/api/reader/content",
            params={
                "class_id": "cls-shared",
                "source_kind": "published",
                "phase": "note",
                "path": "note_knowledge.md",
            },
        )
        assert doc_a.status_code == 200
        assert doc_b.status_code == 200
        assert "Alice专属课堂笔记内容" in doc_a.json()["markdown"]
        assert "Bob专属课堂笔记内容" in doc_b.json()["markdown"]

        # 4. Exclusive scope owned by Alice returns 403 Forbidden to Bob
        rt.central_db.register_scope(uid_a, "class", "cls-alice-private")
        priv = PhaseWorkspace(
            tmp_path, "cls-alice-private", "note", user_id=uid_a
        ).resolve("note_knowledge.md")
        priv.parent.mkdir(parents=True, exist_ok=True)
        priv.write_text("# 讲义知识点笔记\nPrivate\n", encoding="utf-8")

        assert (
            alice.get(
                "/api/reader/content",
                params={
                    "class_id": "cls-alice-private",
                    "source_kind": "published",
                    "phase": "note",
                    "path": "note_knowledge.md",
                },
            ).status_code
            == 200
        )
        assert (
            bob.get(
                "/api/reader/content",
                params={
                    "class_id": "cls-alice-private",
                    "source_kind": "published",
                    "phase": "note",
                    "path": "note_knowledge.md",
                },
            ).status_code
            == 403
        )
        assert (
            bob.get("/api/files/cls-alice-private/note/note_knowledge.md").status_code
            == 403
        )
        assert (
            bob.post("/api/notes/cls-alice-private/generate", json={}).status_code
            == 403
        )

        # Verify directory layout under users/<uid>/
        assert (tmp_path / "users" / uid_a / "settings.json").is_file()
        assert (
            tmp_path / "users" / uid_a / "preference" / "preferences.sqlite3"
        ).is_file()
        assert (
            tmp_path / "users" / uid_a / "learning" / "assessments.sqlite3"
        ).is_file()
        assert not (tmp_path / "settings.json").exists()
    finally:
        rt.stop()


def test_websocket_events_isolated_per_user(tmp_path: Path) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
        cookie_secure=False,
    )
    rt = build_runtime(cfg)
    rt.start()
    try:
        app = create_app(rt)
        with TestClient(app) as alice:
            bob = TestClient(app)
            uid_a = seed_authenticated_client(
                rt, alice, user_id="u-ws-a", canvas_user_id="30001"
            )
            uid_b = seed_authenticated_client(
                rt, bob, user_id="u-ws-b", canvas_user_id="30002"
            )

            with (
                alice.websocket_connect("/ws") as ws_a,
                bob.websocket_connect("/ws") as ws_b,
            ):
                assert ws_a.receive_json()["type"] == "scheduler.updated"
                assert ws_a.receive_json()["type"] == "quota.updated"
                assert ws_b.receive_json()["type"] == "scheduler.updated"
                assert ws_b.receive_json()["type"] == "quota.updated"

                # Emit event scoped to Alice, then event scoped to Bob
                with user_context(uid_a):
                    rt.bus.emit("reader.updated", class_id="alice-only-class")
                with user_context(uid_b):
                    rt.bus.emit("reader.updated", class_id="bob-only-class")

                msg_a = ws_a.receive_json()
                msg_b = ws_b.receive_json()
                assert msg_a == {
                    "type": "reader.updated",
                    "payload": {"class_id": "alice-only-class"},
                }
                assert msg_b == {
                    "type": "reader.updated",
                    "payload": {"class_id": "bob-only-class"},
                }

                # Create a scheduler phase for Alice; Bob's scheduler.updated must NOT contain Alice's phase
                rt.scheduler.create_phase("cls-a", "prepare", (), user_id=uid_a)
                sched_a = ws_a.receive_json()
                sched_b = ws_b.receive_json()
                assert sched_a["type"] == "scheduler.updated"
                assert [p["class_id"] for p in sched_a["payload"]["phases"]] == [
                    "cls-a"
                ]
                assert sched_b["type"] == "scheduler.updated"
                assert sched_b["payload"]["phases"] == []
    finally:
        rt.stop()
