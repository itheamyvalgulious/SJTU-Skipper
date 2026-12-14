from __future__ import annotations

import io
import json
import threading
import wave
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import cli
from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.db import CentralDB, InsufficientCreditsError
from core.db.sqlite import transaction
from core.plugin import Plugin
from core.quota import QuotaExceededError
from core.runtime import build_runtime
from core.scheduler import CancellationEvent, GroupChannel, StepContext, StepWorkspace
from plugins.input import InputPlugin
from plugins.notes import NotesPlugin
from plugins.notes.prompts import NOTE_HEADERS
from plugins.prepare import PreparePlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from plugins.stt import STTPlugin
from plugins.stt import providers as stt_providers
from plugins.stt.client import STTClient
from plugins.vlm import VLMPlugin
from tests.support import FakeLLM, seed_authenticated_client
from tests.test_note_worker import WritingAgent


@pytest.fixture
def central(tmp_path: Path) -> Iterator[CentralDB]:
    with closing(CentralDB(tmp_path / "central.sqlite3")) as db:
        yield db


def test_repeat_login_preserves_account(central: CentralDB) -> None:
    name = 'O\'Reilly "同学"?'
    user = central.upsert_canvas_user(
        "canvas-a",
        login_id="alice",
        display_name=name,
        canvas_base_url="https://canvas.test",
        canvas_token="first",
        explicit_user_id="u-alice",
        initial_stt=3,
        initial_llm=-1,
    )
    uid = user["id"]
    assert uid == "u-alice"
    assert user["roles"] == ["user"]
    assert "canvas_token" not in user
    assert central.get_user(uid) == user
    assert central.find_user("alice") == central.find_user("canvas-a") == user
    assert central.find_user(uid) == user
    assert central.get_balances(uid) == {"stt": 3, "llm": 0}
    central.set_user_roles(uid, {"root"})
    central.adjust_credits(uid, "stt", -1, reason="usage")
    again = central.upsert_canvas_user(
        " canvas-a ", canvas_base_url="https://canvas.test", explicit_user_id="other"
    )
    assert again["id"] == uid
    assert again["roles"] == ["root"]
    assert again["display_name"] == name
    assert central.get_canvas_credentials(uid) == ("https://canvas.test", "first")
    central.upsert_canvas_user(
        "canvas-a", canvas_base_url="https://canvas.test", canvas_token="second"
    )
    assert central.get_canvas_credentials(uid) == ("https://canvas.test", "second")
    assert central.get_balances(uid) == {"stt": 2, "llm": 0}
    assert sorted(
        (entry["bucket"], entry["delta"], entry["ref_key"])
        for entry in central.list_ledger(uid)
        if entry["reason"] == "initial_grant"
    ) == [("llm", 0, "signup"), ("stt", 3, "signup")]


def test_numeric_ids_and_ambiguous_lookup(central: CentralDB) -> None:
    central.upsert_canvas_user(
        "a", canvas_base_url="https://canvas.test", explicit_user_id="u99"
    )
    first = central.upsert_canvas_user(
        "b",
        canvas_base_url="https://canvas.test",
        explicit_user_id="009",
        login_id="10",
    )
    second = central.upsert_canvas_user(
        "c", canvas_base_url="https://canvas.test", initial_llm=7
    )
    assert second["id"] == "10"
    assert central.find_user("10") == second
    assert first["id"] == "009"
    assert central.get_user("10") == second
    assert {u["id"]: u["credits"] for u in central.list_users()}["10"]["llm"] == 7


def test_scope_validation_for_missing_user(central: CentralDB) -> None:
    with pytest.raises(ValueError):
        central.register_scope("missing", "invalid", "x")
    central.register_scope("missing", "class", "x")
    assert central.list_scopes("missing") == []


def test_scope_ownership_and_metadata(central: CentralDB) -> None:
    a = central.upsert_canvas_user("a", canvas_base_url="https://canvas.test")["id"]
    b = central.upsert_canvas_user("b", canvas_base_url="https://canvas.test")["id"]
    central.register_scope(a, "class", "x", {"title": "old"})
    original = central.list_scopes(a)[0]
    meta = {"title": "'课次'?", "parts": [1, {"done": True}]}
    central.register_scope(a, "class", "x", meta)
    central.register_scope(b, "course", "x")
    assert central.list_scopes(a, scope_kind="class") == [original | {"meta": meta}]
    assert central.owns_scope(a, "class", "x")
    assert not central.owns_scope(a, "course", "x")
    assert central.scope_owned_by_others(b, "class", "x")
    assert not central.scope_owned_by_others(b, "class", "y")
    central.register_scope(b, "class", "x")
    assert not central.scope_owned_by_others(b, "class", "x")
    assert central.list_scopes(b, scope_kind="course")[0]["meta"] == {}


def test_scope_and_role_updates(central: CentralDB) -> None:
    uid = central.upsert_canvas_user("a", canvas_base_url="https://canvas.test")["id"]
    with pytest.raises(ValueError), transaction(central._engine, write=True) as session:
        CentralDB._register_scope(session, uid, "class", "x", {})
        raise ValueError("rollback")
    assert not central.owns_scope(uid, "class", "x")
    central.register_scope(uid, "class", "x")
    with pytest.raises(KeyError):
        central.set_user_roles("missing", {"root"})
    assert central.set_user_roles(uid, set())["roles"] == []
    assert central.get_user(uid)["roles"] == []
    assert central.owns_scope(uid, "class", "x")


def test_credit_clamp_and_absolute_ledger(central: CentralDB) -> None:
    uid = central.upsert_canvas_user(
        "a", canvas_base_url="https://canvas.test", initial_stt=5, initial_llm=2
    )["id"]
    reason = 'O\'Reilly "补扣"?'
    assert (
        central.adjust_credits(
            uid, "stt", -8, reason=reason, ref_key="x?", allow_clamp_zero=True
        )
        == 0
    )
    central.adjust_credits(uid, "stt", -1, reason="empty", allow_clamp_zero=True)
    central.adjust_credits(uid, "stt", 0, reason="noop")
    assert central.set_credits(uid, "stt", 0, reason="reset") == 0
    assert central.set_credits(uid, "stt", 4, reason="grant") == 4
    central.adjust_credits(uid, "llm", 1, reason="other")
    assert central.get_balances(uid) == {"stt": 4, "llm": 3}
    entries = central.list_ledger(uid, bucket="stt")
    assert [(e["delta"], e["reason"], e["ref_key"]) for e in entries] == [
        (4, "grant", ""),
        (0, "reset", ""),
        (-5, reason, "x?"),
        (5, "initial_grant", "signup"),
    ]
    assert central.list_ledger(uid, bucket="stt", limit=0) == entries[:1]
    assert central.list_ledger(uid, limit=2)[1] == entries[0]


def test_rejected_changes_preserve_ledger(central: CentralDB) -> None:
    uid = central.upsert_canvas_user(
        "a", canvas_base_url="https://canvas.test", initial_llm=2
    )["id"]
    before = central.list_ledger(uid)
    with pytest.raises(InsufficientCreditsError) as exc:
        central.adjust_credits(uid, "llm", -3, reason="overdraw")
    assert (exc.value.bucket, exc.value.balance, exc.value.required) == ("llm", 2, 3)
    with pytest.raises(ValueError):
        central.set_credits(uid, "llm", -1, reason="negative")
    with pytest.raises(ValueError):
        central.adjust_credits(uid, "unknown", 1, reason="invalid")
    with pytest.raises(KeyError):
        central.adjust_credits("missing", "stt", 1, reason="grant")
    with pytest.raises(KeyError):
        central.set_credits("missing", "llm", 1, reason="grant")
    assert central.get_balance(uid, "llm") == 2
    assert central.list_ledger(uid) == before
    assert central.list_ledger("missing") == []


def test_concurrent_debits_prevent_overdraft(central: CentralDB) -> None:
    uid = central.upsert_canvas_user(
        "a", canvas_base_url="https://canvas.test", initial_stt=1
    )["id"]
    start = threading.Barrier(2, timeout=5)

    def debit(db: CentralDB) -> int | None:
        start.wait()
        try:
            return db.adjust_credits(uid, "stt", -1, reason="usage")
        except InsufficientCreditsError as exc:
            assert (exc.bucket, exc.balance, exc.required) == ("stt", 0, 1)
            return None

    with closing(CentralDB(central.path)) as other, ThreadPoolExecutor(2) as pool:
        results = list(pool.map(debit, (central, other)))
        assert results.count(0) == results.count(None) == 1
        assert other.get_balance(uid, "stt") == 0
    entries = central.list_ledger(uid, bucket="stt")
    assert [(e["reason"], e["delta"]) for e in entries] == [
        ("usage", -1),
        ("initial_grant", 1),
    ]


def test_concurrent_signup_grants_once(central: CentralDB) -> None:
    start = threading.Barrier(2, timeout=5)

    def signup(db: CentralDB) -> str:
        start.wait()
        return db.upsert_canvas_user(
            "same", canvas_base_url="https://canvas.test", initial_stt=3, initial_llm=7
        )["id"]

    with closing(CentralDB(central.path)) as other, ThreadPoolExecutor(2) as pool:
        first, second = pool.map(signup, (central, other))
    assert first == second
    assert central.get_balances(first) == {"stt": 3, "llm": 7}
    assert sorted((e["bucket"], e["delta"]) for e in central.list_ledger(first)) == [
        ("llm", 7),
        ("stt", 3),
    ]


class _InjectedLLMPlugin(Plugin):
    id = "llm"
    provides = ("llm",)

    def __init__(self, service):
        self._service = service

    def setup(self, ctx):
        ctx.register_service("llm", self._service)


def _make_wav_bytes(duration_seconds: float = 1.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    nframes = int(duration_seconds * rate)
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * nframes)
    return buf.getvalue()


def test_stt_providers_and_compatible_headers() -> None:
    assert stt_providers.provider_names() == (
        "compatible",
        "google",
        "aliyun_paraformer",
        "tencent_asr",
    )

    seen_headers: dict[str, str] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_headers["authorization"] = request.headers.get("authorization", "")
        seen_headers["x-api-key"] = request.headers.get("x-api-key", "")
        return httpx2.Response(
            200,
            json={
                "duration_ms": 1000,
                "segments": [{"start_ms": 0, "end_ms": 1000, "text": "测试语音"}],
            },
        )

    settings_values = {
        "stt.server_url": "https://custom-stt.example.com",
        "stt.api_key": "my-byok-stt-secret",
        "stt.language": "Chinese",
        "stt.max_attempts": 1,
    }
    client = STTClient.create(
        settings_values.get,
        timeout=5.0,
        transport=httpx2.MockTransport(handler),
    )
    try:
        res = client.transcribe(_make_wav_bytes(1.0), language="Chinese", context="")
        assert res["segments"][0]["text"] == "测试语音"
        assert seen_headers["authorization"] == "Bearer my-byok-stt-secret"
        assert seen_headers["x-api-key"] == "my-byok-stt-secret"
    finally:
        client.close()


def test_platform_charges_and_exemptions(tmp_path: Path, monkeypatch) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        initial_stt_credits=100,
        initial_llm_credits=500,
    )
    fake_llm = FakeLLM(
        [
            {
                "content": "Board equation E = mc^2",
                "finish_reason": "stop",
                "model": "platform/vlm",
                "usage": {"input": 120, "output": 30, "totalTokens": 150},
            },
            {
                "error": {"code": "upstream_error", "message": "provider 500"},
                "finish_reason": "error",
            },
        ]
    )
    rt = build_runtime(
        cfg,
        plugins=[
            SettingsPlugin(),
            _InjectedLLMPlugin(fake_llm),
            STTPlugin(),
            VLMPlugin(),
        ],
    )
    rt.start()
    try:
        user = rt.central_db.upsert_canvas_user(
            "40001",
            canvas_base_url=rt.config.canvas_base_url,
            login_id="quota_tester",
            display_name="Quota Tester",
            initial_stt=100,
            initial_llm=500,
            explicit_user_id="u-quota",
        )
        uid = user["id"]
        assert rt.quota.get_balances(uid) == {"stt": 100, "llm": 500}

        stt_plugin: STTPlugin = rt.services.require("stt")._plugin
        vlm_plugin: VLMPlugin = rt.services.require("vlm")._plugin
        settings = rt.services.require("settings")

        should_fail_stt = False

        class BatchFakeProvider:
            supports_stream = False
            max_window = 60.0

            def metadata(self, _ctx: str):
                return {}

            def transcribe(self, wav: bytes):
                if should_fail_stt:
                    raise RuntimeError("STT backend crashed")
                with wave.open(io.BytesIO(wav), "rb") as handle:
                    dur_ms = (handle.getnframes() / handle.getframerate()) * 1000.0
                return {
                    "duration_ms": dur_ms,
                    "segments": [{"start_ms": 0, "end_ms": dur_ms, "text": "定理一"}],
                }

            def close(self):
                pass

        monkeypatch.setattr(
            "plugins.stt.plugin.providers.create_provider",
            lambda *a, **kw: BatchFakeProvider(),
        )

        # 1. Platform STT chunk succeeds -> deducts exact seconds (10s -> balance 90)
        with (
            user_context(uid),
            StepWorkspace(tmp_path, "lec1", "prepare", "stt_0000", user_id=uid) as ws,
        ):
            pcm_path = ws.path("audio/stt_0000.pcm")
            pcm_path.parent.mkdir(parents=True, exist_ok=True)
            pcm_path.write_bytes(b"\x00\x00" * (16000 * 10))
            ctx = StepContext(
                uid,
                ws.scope,
                "prepare",
                "stt_0000",
                "stt_0000",
                ws,
                GroupChannel(),
                CancellationEvent(),
            )
            stt_plugin.run_stt_chunk(ctx, 0.0, 10.0)
        assert rt.quota.get_balance("stt", uid) == 90

        # 2. Platform STT chunk fails -> deducts 0 seconds (balance remains 90)
        should_fail_stt = True
        with (
            user_context(uid),
            StepWorkspace(tmp_path, "lec1", "prepare", "stt_0001", user_id=uid) as ws,
        ):
            pcm_path = ws.path("audio/stt_0001.pcm")
            pcm_path.parent.mkdir(parents=True, exist_ok=True)
            pcm_path.write_bytes(b"\x00\x00" * (16000 * 15))
            ctx = StepContext(
                uid,
                ws.scope,
                "prepare",
                "stt_0001",
                "stt_0001",
                ws,
                GroupChannel(),
                CancellationEvent(),
            )
            stt_plugin.run_stt_chunk(ctx, 10.0, 25.0)
        assert rt.quota.get_balance("stt", uid) == 90

        should_fail_stt = False
        with user_context(uid):
            settings.set("stt.api_key", "user-own-stt-key")
            assert not stt_plugin.is_byok()
            settings.set("stt.use_personal", True)
            assert stt_plugin.is_byok()
            with StepWorkspace(
                tmp_path, "lec1", "prepare", "stt_0002", user_id=uid
            ) as ws:
                pcm_path = ws.path("audio/stt_0002.pcm")
                pcm_path.parent.mkdir(parents=True, exist_ok=True)
                pcm_path.write_bytes(b"\x00\x00" * (16000 * 12))
                ctx = StepContext(
                    uid,
                    ws.scope,
                    "prepare",
                    "stt_0002",
                    "stt_0002",
                    ws,
                    GroupChannel(),
                    CancellationEvent(),
                )
                stt_plugin.run_stt_chunk(ctx, 25.0, 37.0)
            settings.set("stt.use_personal", False)
            assert not stt_plugin.is_byok()
            assert settings.get("stt.api_key") == "user-own-stt-key"
            settings.set("stt.provider", "google")
            assert not stt_plugin.is_byok()
            settings.set("stt.use_personal", True)
            assert stt_plugin.is_byok()
        assert rt.quota.get_balance("stt", uid) == 90

        # 4. VLM call succeeds -> deducts 150 llm credits (500 -> 350); failed VLM call deducts 0!
        frame_img = np.full((32, 32), 255, dtype=np.uint8)
        from plugins.vlm.board import BoardStore
        from plugins.vlm.plugin import VideoFrame

        with (
            user_context(uid),
            StepWorkspace(tmp_path, "lec1", "prepare", "vlm_0000", user_id=uid) as ws,
        ):
            ctx = StepContext(
                uid,
                ws.scope,
                "prepare",
                "vlm_0000",
                "vlm_0000",
                ws,
                GroupChannel(),
                CancellationEvent(),
            )
            recs = vlm_plugin._recognize(
                ctx, 0.0, 5.0, [VideoFrame(frame_img, 1.0)], BoardStore()
            )
            assert len(recs) == 1
            assert rt.quota.get_balance("llm", uid) == 350

            # Second scripted VLM response returns an error -> 0 credits charged
            recs_err = vlm_plugin._recognize(
                ctx, 5.0, 10.0, [VideoFrame(frame_img, 6.0)], BoardStore()
            )
            assert recs_err == []
            assert rt.quota.get_balance("llm", uid) == 350

        # 5. Exhaust llm credits -> precheck rejects VLM/LLM call with QuotaExceededError
        rt.quota.set_balance(uid, "llm", 0, reason="exhaust_test")
        with (
            user_context(uid),
            StepWorkspace(tmp_path, "lec1", "prepare", "vlm_0002", user_id=uid) as ws,
        ):
            ctx = StepContext(
                uid,
                ws.scope,
                "prepare",
                "vlm_0002",
                "vlm_0002",
                ws,
                GroupChannel(),
                CancellationEvent(),
            )
            with pytest.raises(QuotaExceededError):
                vlm_plugin._recognize(
                    ctx, 10.0, 15.0, [VideoFrame(frame_img, 11.0)], BoardStore()
                )
    finally:
        rt.stop()


def test_exhausted_stt_produces_visual_notes(tmp_path: Path, monkeypatch) -> None:
    from plugins.notes import pipeline

    writer = WritingAgent()
    modes = []
    adapt = pipeline.adapt_prompt_for_visual_only

    def capture(prompt, visual_only):
        modes.append(visual_only)
        return adapt(prompt, visual_only)

    monkeypatch.setattr(pipeline, "adapt_prompt_for_visual_only", capture)

    class PureVisualTestAgent(Plugin):
        id = "agent"
        requires = ("settings",)
        provides = ("agent",)

        def setup(self, ctx):
            ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=2)
            ctx.register_service("agent", writer)

    cfg = AppConfig(
        data_dir=tmp_path,
        initial_stt_credits=0,
        initial_llm_credits=100_000,
    )
    fake_llm = FakeLLM(
        [
            {
                "content": "## 定理（柯西准则）\n数列 $(a_n)$ 收敛当且仅当它是柯西列．",
                "finish_reason": "stop",
                "model": "platform/vlm",
                "usage": {"input": 50, "output": 25, "totalTokens": 75},
            }
        ]
    )
    rt = build_runtime(
        cfg,
        plugins=[
            SettingsPlugin(),
            _InjectedLLMPlugin(fake_llm),
            PureVisualTestAgent(),
            STTPlugin(),
            VLMPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
            InputPlugin(),
            PreparePlugin(),
        ],
    )
    rt.start()
    try:
        user = rt.central_db.upsert_canvas_user(
            "50001",
            canvas_base_url=rt.config.canvas_base_url,
            login_id="degrade_user",
            display_name="Degrade User",
            initial_stt=0,
            initial_llm=100_000,
            explicit_user_id="u-degrade",
        )
        uid = user["id"]
        assert rt.quota.get_balance("stt", uid) == 0

        import subprocess

        local_mp4 = tmp_path / "users" / uid / "uploads" / "lecture_with_audio.mp4"
        local_mp4.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=white:s=64x64:d=2:r=4",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(local_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        done = threading.Event()

        def on_sched(event):
            phases = event.get("state", {}).get("phases", [])
            if any(
                p.get("user_id") == uid
                and p.get("phase") == "note"
                and p.get("state") == "completed"
                for p in phases
            ):
                done.set()

        rt.bus.on("scheduler.updated", on_sched)

        with user_context(uid):
            rt.services.require("settings").set_many(
                {"notes.chunks_enabled": False, "notes.review_enabled": False}
            )
            created = rt.services.require("prepare").create_manual(
                "柯西收敛讲义", str(local_mp4), kind="recording", auto_note=True
            )
            class_id = created["class_id"]

        assert done.wait(5.0), (
            "Degraded pure-visual prepare -> note pipeline did not finish"
        )

        with user_context(uid):
            docs = rt.services.require("reader").list_documents(class_id)
            assert docs["visual_only"] is True
            assert docs["visual_only_reason"] == "stt_quota_exhausted"
            assert {d["path"] for d in docs["published"]} == set(NOTE_HEADERS)
            body = rt.services.require("reader").get_content(
                class_id, "published", "note", "note_knowledge.md"
            )["markdown"]
            assert body.strip()
            assert rt.central_db.owns_scope(uid, "class", class_id)
        assert [session.role for session in writer.sessions] == ["note_writer"]
        assert modes and all(modes)
    finally:
        rt.stop()


def test_admin_api_and_cli_quota_commands(tmp_path: Path, capsys) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        initial_stt_credits=36000,
        initial_llm_credits=1000,
    )
    rt = build_runtime(cfg)
    rt.start()
    try:
        app = create_app(rt)
        with TestClient(app) as admin_client:
            normal_client = TestClient(app)
            seed_authenticated_client(rt, admin_client, roles={"root"})
            uid_student = seed_authenticated_client(
                rt,
                normal_client,
                user_id="u-stu",
                canvas_user_id="90002",
                login_id="stu1",
            )

            # Non-admin receives 403
            assert normal_client.get("/api/admin/users").status_code == 403
            assert (
                normal_client.post(
                    f"/api/admin/users/{uid_student}/credits",
                    json={"bucket": "stt", "delta": 600, "reason": "hack"},
                ).status_code
                == 403
            )

            # Admin grants +1800 stt seconds and sets llm balance to 5000
            r1 = admin_client.post(
                f"/api/admin/users/{uid_student}/credits",
                json={"bucket": "stt", "delta": 1800, "reason": "bonus_minutes"},
            )
            assert r1.status_code == 200
            assert r1.json()["credits"]["stt"] == 37800

            r2 = admin_client.post(
                f"/api/admin/users/{uid_student}/credits",
                json={"bucket": "llm", "balance": 5000, "reason": "reset_pool"},
            )
            assert r2.status_code == 200
            assert r2.json()["credits"]["llm"] == 5000

            ledger = admin_client.get(f"/api/admin/users/{uid_student}/ledger").json()[
                "entries"
            ]
            reasons = [entry["reason"] for entry in ledger]
            assert "bonus_minutes" in reasons
            assert "reset_pool" in reasons
    finally:
        rt.stop()

    # Verify CLI subcommands against central.sqlite3
    capsys.readouterr()
    assert (
        cli.main(
            [
                "quota",
                "--data-dir",
                str(tmp_path),
                "grant",
                "stu1",
                "llm",
                "250",
                "--reason",
                "cli_bonus",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["credits"]["llm"] == 5250

    assert (
        cli.main(
            ["quota", "--data-dir", str(tmp_path), "ledger", "stu1", "--bucket", "llm"]
        )
        == 0
    )
    ledger_out = json.loads(capsys.readouterr().out)
    assert any(item["reason"] == "cli_bonus" for item in ledger_out["ledger"])

    assert cli.main(["users", "--data-dir", str(tmp_path), "list"]) == 0
    users_out = json.loads(capsys.readouterr().out)
    assert {u["id"] for u in users_out["users"]} == {uid_student, "u-test-1"}
