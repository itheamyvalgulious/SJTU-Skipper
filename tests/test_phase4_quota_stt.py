from __future__ import annotations

import io
import json
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import cli
from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.plugin import Plugin
from core.quota import QuotaExceededError
from core.runtime import build_runtime
from core.scheduler import CancellationEvent, GroupChannel, StepContext, StepWorkspace
from plugins.agent.plugin import AgentPlugin
from plugins.input import InputPlugin
from plugins.notes import NotesPlugin
from plugins.notes.prompts import NOTE_HEADERS, VISUAL_ONLY_NOTICE
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from plugins.stt import STTPlugin
from plugins.stt import providers as stt_providers
from plugins.stt.client import STTClient
from plugins.vlm import VLMPlugin
from tests.support import TEST_MASTER_KEY, FakeLLM, seed_authenticated_client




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


def test_stt_compatible_client_sends_api_key_headers_and_registers_all_providers() -> None:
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


def test_stt_and_llm_quota_accounting_failure_exemption_and_byok_exemption(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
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
        plugins=[SettingsPlugin(), _InjectedLLMPlugin(fake_llm), STTPlugin(), VLMPlugin()],
    )
    rt.start()
    try:
        user = rt.central_db.upsert_canvas_user(
            "40001",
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
                "lec1",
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
                "lec1",
                "prepare",
                "stt_0001",
                "stt_0001",
                ws,
                GroupChannel(),
                CancellationEvent(),
            )
            stt_plugin.run_stt_chunk(ctx, 10.0, 25.0)
        assert rt.quota.get_balance("stt", uid) == 90

        # 3. BYOK STT (user sets stt.api_key or cloud provider) -> deducts 0 seconds!
        should_fail_stt = False
        with user_context(uid):
            settings.set("stt.api_key", "user-own-stt-key")
            assert stt_plugin.is_byok() is True
            with StepWorkspace(tmp_path, "lec1", "prepare", "stt_0002", user_id=uid) as ws:
                pcm_path = ws.path("audio/stt_0002.pcm")
                pcm_path.parent.mkdir(parents=True, exist_ok=True)
                pcm_path.write_bytes(b"\x00\x00" * (16000 * 12))
                ctx = StepContext(
                    uid,
                    "lec1",
                    "prepare",
                    "stt_0002",
                    "stt_0002",
                    ws,
                    GroupChannel(),
                    CancellationEvent(),
                )
                stt_plugin.run_stt_chunk(ctx, 25.0, 37.0)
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
                "lec1",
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
                "lec1",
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


def test_e2e_stt_exhausted_degrades_to_pure_visual_notes_and_switches_prompt(
    tmp_path: Path, monkeypatch
) -> None:
    """End-to-end degradation test: stt balance == 0 -> STT skips without failing prepare -> VLM produces visual.jsonl -> Notes uses pure-visual prompt & publishes notes."""
    from core.plugin import Plugin

    captured_systems: list[str] = []

    class PureVisualTestAgent(Plugin):
        id = "agent"
        requires = ("settings",)
        provides = ("agent",)

        def setup(self, ctx):
            ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=2)
            ctx.register_service("agent", SimpleNamespace(create_session=self.create_session, run=self.run, close=self.close, cancel=self.cancel))

        def create_session(self, **kwargs):
            captured_systems.append(str(kwargs.get("system_prompt") or ""))
            self._ws = kwargs["workspace"]
            return SimpleNamespace(id="sess-pv")

        def run(self, session_id, prompt, on_event=None):
            self._ws.write(
                "note_knowledge.md",
                "# 完整笔记：知识\n\n## 柯西序列\n\n由画面板书可得柯西收敛准则．\n",
            )
            self._ws.write("note_gossip.md", "# 完整笔记：闲话与分享\n\n")
            self._ws.write("note_notice.md", "# 完整笔记：通知\n\n")
            return SimpleNamespace(error=None, review_passed=True)

        def close(self, session_id):
            pass

        def cancel(self, session_id):
            pass

    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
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
        ],
    )
    rt.start()
    try:
        user = rt.central_db.upsert_canvas_user(
            "50001",
            login_id="degrade_user",
            display_name="Degrade User",
            initial_stt=0,
            initial_llm=100_000,
            explicit_user_id="u-degrade",
        )
        uid = user["id"]
        assert rt.quota.get_balance("stt", uid) == 0

        import subprocess

        local_mp4 = tmp_path / "lecture_with_audio.mp4"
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
            created = rt.services.require("input").create_manual(
                "柯西收敛讲义", str(local_mp4), kind="recording", auto_note=True
            )
            class_id = created["class_id"]

        assert done.wait(5.0), "Degraded pure-visual prepare -> note pipeline did not finish"

        with user_context(uid):
            docs = rt.services.require("reader").list_documents(class_id)
            assert docs["visual_only"] is True
            assert docs["visual_only_reason"] == "stt_quota_exhausted"
            assert {d["path"] for d in docs["published"]} == set(NOTE_HEADERS)
            body = rt.services.require("reader").get_content(
                class_id, "published", "note", "note_knowledge.md"
            )["markdown"]
            assert "柯西" in body

        assert captured_systems, "Note writer agent was not invoked"
        assert VISUAL_ONLY_NOTICE in captured_systems[-1]
        assert "课堂语音转写与板书增量" not in captured_systems[-1]
    finally:
        rt.stop()


def test_admin_api_and_cli_quota_commands(tmp_path: Path, capsys) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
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
            seed_authenticated_client(
                rt,
                admin_client,
                user_id="u-admin",
                canvas_user_id="90001",
                login_id="admin1",
                is_admin=True,
            )
            uid_student = seed_authenticated_client(
                rt,
                normal_client,
                user_id="u-stu",
                canvas_user_id="90002",
                login_id="stu1",
                is_admin=False,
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

            ledger = admin_client.get(
                f"/api/admin/users/{uid_student}/ledger"
            ).json()["entries"]
            reasons = [entry["reason"] for entry in ledger]
            assert "bonus_minutes" in reasons
            assert "reset_pool" in reasons
    finally:
        rt.stop()

    # Verify CLI subcommands against central.sqlite3
    capsys.readouterr()
    assert cli.main(["quota", "--data-dir", str(tmp_path), "grant", "stu1", "llm", "250", "--reason", "cli_bonus"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["credits"]["llm"] == 5250

    assert cli.main(["quota", "--data-dir", str(tmp_path), "ledger", "stu1", "--bucket", "llm"]) == 0
    ledger_out = json.loads(capsys.readouterr().out)
    assert any(item["reason"] == "cli_bonus" for item in ledger_out["ledger"])

    assert cli.main(["users", "--data-dir", str(tmp_path), "list"]) == 0
    users_out = json.loads(capsys.readouterr().out)
    assert len(users_out["users"]) == 2
