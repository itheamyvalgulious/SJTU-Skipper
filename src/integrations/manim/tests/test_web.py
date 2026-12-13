from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.agent_types import IPCMethod
from core.plugin import Plugin
from core.runtime import build_runtime
from integrations.manim import web
from integrations.manim.lecture_video.llm import (
    Client,
    GenerationTimeout,
    TransientAPIError,
)
from integrations.manim.lecture_video.progress import report_stage
from integrations.manim.model import MANIM_ROLE, configured_model
from tests.support import TEST_MASTER_KEY, seed_authenticated_client


def catalog(inputs=("text", "image")):
    return {
        "roles": {
            MANIM_ROLE: {"provider": "saved", "model": "v1", "thinkingLevel": "high"}
        },
        "providers": [
            {
                "id": "saved",
                "configured": True,
                "baseUrl": "https://example.invalid",
                "models": [{"id": "v1", "input": list(inputs), "maxTokens": 8192}],
            }
        ],
    }


def test_published_notes_api_uses_saved_model_and_publishes_subtitles(
    tmp_path, monkeypatch
):
    for key in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL"):
        monkeypatch.delenv(key, raising=False)

    user_root = tmp_path / "users" / "u-manim"
    current = user_root / "classes" / "current" / "phases" / "note"
    current.mkdir(parents=True)
    notes = current / "note_knowledge.md"
    notes.write_text("# 已发布讲义", encoding="utf-8")
    unpublished = user_root / "sessions" / "old"
    (unpublished / "notes").mkdir(parents=True)
    (unpublished / "notes" / "note_knowledge.md").write_text(
        "# 旧版讲义", encoding="utf-8"
    )
    (unpublished / "manim").mkdir()
    (unpublished / "manim" / "video.mp4").write_bytes(b"private")
    unfinished = user_root / "classes" / "draft" / "phases" / "note"
    unfinished.mkdir(parents=True)
    (unfinished / "chunk_note_knowledge.md").write_text("# 分段笔记", encoding="utf-8")

    video = tmp_path / "generated.mp4"
    video.write_bytes(b"mock media")
    srt = tmp_path / "subtitles.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:03,250\n讲义内容 1,000 件\n", encoding="utf-8"
    )
    llm = Mock()
    llm.call.side_effect = [catalog(), {"content": "Outline", "finish_reason": "stop"}]

    def generate(input_path, output_root, *, settings, transport):
        assert input_path == notes
        assert (
            output_root == user_root / "manim-runs" / "classes" / "current" / "concise"
        )
        assert settings.model == "saved/v1"
        assert settings.workers == "all"
        stage = "3/7"
        report_stage(stage)
        state = runtime.services.require("manim-video").list_lectures()
        assert state["active"] == "class:current"
        entry = next(
            item for item in state["lectures"] if item["id"] == "class:current"
        )
        assert entry["status"] == stage
        model = Client(
            settings, tmp_path / "cache", [], lambda: None, transport=transport
        )
        assert (
            model.call("course-understanding", "Plan from notes", {"source": "讲义"})
            == "Outline"
        )
        return {"status": "assembled_with_warnings", "video": video, "subtitles": srt}

    monkeypatch.setattr(web, "generate_concise", generate)
    monkeypatch.setattr(
        web,
        "Thread",
        lambda target, args, **kwargs: SimpleNamespace(start=lambda: target(*args)),
    )

    class MockLLMPlugin(Plugin):
        id = "llm"
        provides = ("llm",)

        def setup(self, ctx):
            ctx.register_service("llm", llm)

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, master_key=TEST_MASTER_KEY, cookie_secure=False),
        plugins=[MockLLMPlugin(), web.ManimVideoPlugin()],
    )
    with TestClient(create_app(runtime)) as client:
        seed_authenticated_client(
            runtime, client, user_id="u-manim", canvas_user_id="99100"
        )
        llm.register_role.assert_called_once()
        assert llm.register_role.call_args.args[:2] == ("manim-video", MANIM_ROLE)
        entries = client.get("/api/manim").json()["lectures"]
        assert [item["id"] for item in entries] == ["class:current"]
        assert client.get("/api/manim/session%3Aold/media/video.mp4").status_code == 400
        assert client.post("/api/manim/session%3Aold/generate").status_code == 400
        assert client.post("/api/manim/class%3Adraft/generate").status_code == 404
        assert client.post("/api/manim/class%3A../generate").status_code == 400
        assert client.post("/api/manim/class%3Acurrent/generate").json()["ok"]
        entries = client.get("/api/manim").json()["lectures"]
        entry = next(item for item in entries if item["id"] == "class:current")
        assert entry["status"] and entry["status"] != "3/7"
        assert client.get(entry["video"]).content == b"mock media"
        track = client.get(entry["subtitles"])
        assert track.headers["content-type"].startswith("text/vtt")
        assert track.text.startswith("WEBVTT\n\n1\n00:00:00.000 --> 00:00:03.250")
        assert (
            track.text.splitlines()[4]
            == srt.read_text(encoding="utf-8").splitlines()[2]
        )
        assert (
            client.get("/api/manim/class%3Acurrent/media/note_knowledge.md").status_code
            == 404
        )

    (method,) = llm.call.call_args.args
    params = llm.call.call_args.kwargs
    assert method == IPCMethod.GENERATE
    assert params["role"] == MANIM_ROLE
    assert params["expected_model"] == "saved/v1"
    assert params["expected_reasoning"] == "high"
    assert params["max_tokens"] == 8192
    assert params["timeout_ms"] == 600_000
    assert "api_key" not in params


def test_long_web_request_reports_timeout_without_recomputing_cached_outline(tmp_path):
    llm = Mock()
    llm.call.side_effect = [
        catalog(("text",)),
        {"content": "Outline", "finish_reason": "stop"},
        {"error": {"code": "generation_timeout"}},
    ]
    settings, transport = configured_model(llm)
    ledger = []
    client = Client(settings, tmp_path, ledger, lambda: None, transport=transport)
    assert client.call("course-understanding", "Plan", {}) == "Outline"
    with pytest.raises(TransientAPIError) as error:
        client.call("concise-director", "Plan", {})
    assert isinstance(error.value.__cause__, GenerationTimeout)
    assert error.value.__cause__.seconds == 600
    assert client.call("course-understanding", "Plan", {}) == "Outline"
    assert llm.call.call_count == 3
    assert ledger[-1]["status"] == "failed"
