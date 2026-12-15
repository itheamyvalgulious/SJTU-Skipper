from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.runtime import build_runtime
from core.scheduler.models import ProcessError
from plugins.builtin import builtin_plugins
from plugins.input.media_cache import MediaCache
from plugins.input.remote_url import (
    REMOTE_VIDEO_FAILURE_MESSAGE,
    friendly_remote_media_error,
)
from tests.support import seed_authenticated_client


def test_remote_video_failure_message_is_fixed_and_site_agnostic():
    message = friendly_remote_media_error("无法解析", "Invalid data found")
    assert message.startswith(REMOTE_VIDEO_FAILURE_MESSAGE)
    assert "Invalid data found" in message
    bare = friendly_remote_media_error("无法解析")
    assert bare.startswith(REMOTE_VIDEO_FAILURE_MESSAGE)


def test_prepare_manual_accepts_any_https_url_without_site_detection(
    tmp_path, monkeypatch
):
    cfg = AppConfig(data_dir=tmp_path, cookie_secure=False)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    try:
        captured: dict[str, str] = {}

        def fake_create_manual(
            title, source, kind="recording", auto_note=True, course_id=""
        ):
            captured.update(title=title, source=source, kind=kind)
            return {"ok": True, "class_id": "cls-remote"}

        service = rt.services.require("prepare")
        monkeypatch.setattr(service, "create_manual", fake_create_manual)
        client = TestClient(create_app(rt))
        seed_authenticated_client(rt, client, user_id="u-remote")
        for url in (
            "https://www.bilibili.com/video/BV1xx411c7mD/",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://example.com/lecture.mp4",
            "https://cdn.example.com/live/stream.m3u8?token=1",
            "  https://example.com/padded.mp4  ",
        ):
            response = client.post(
                "/api/prepare/manual",
                json={
                    "source": url,
                    "title": "课程",
                    "kind": "recording",
                    "auto_note": False,
                },
            )
            assert response.status_code == 200, response.text
            assert response.json()["class_id"] == "cls-remote"
            assert captured["source"] == url.strip()
    finally:
        rt.stop()


def test_media_cache_rejects_html_webpage_response(tmp_path):
    class FakeResponse:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"content-type": "text/html; charset=utf-8"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        @contextmanager
        def stream(self, method, url, headers=None):
            yield FakeResponse()

    downloader = SimpleNamespace(_make_client=lambda: FakeClient())
    cache = MediaCache(
        downloader,
        "https://example.com/watch",
        tmp_path / "video.mp4",
        None,
        SimpleNamespace(total=0),
    )
    try:
        with pytest.raises(OSError) as exc_info:
            cache.start()
        message = str(exc_info.value)
        assert message.startswith(REMOTE_VIDEO_FAILURE_MESSAGE)
        assert "网页内容而非视频文件" in message
        assert "text/html" in message
    finally:
        cache.close()


def test_recording_metadata_wraps_ffprobe_failure_for_remote_url(tmp_path):
    cfg = AppConfig(data_dir=tmp_path, cookie_secure=False)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    try:

        def fail_ffprobe(*args, **kwargs):
            raise ProcessError(
                1,
                ["ffprobe"],
                stderr="Invalid data found when processing input",
            )

        ctx = SimpleNamespace(
            user_id="u-remote",
            is_cancelled=lambda: False,
            report_progress=lambda *args, **kwargs: None,
            run_process=fail_ffprobe,
        )
        plugin = rt.services.require("input")._plugin
        with pytest.raises(RuntimeError) as exc_info:
            plugin._recording_metadata(
                {"class_id": "cls-1", "sources": ["https://example.com/not-video"]},
                ctx,
            )
        message = str(exc_info.value)
        assert message.startswith(REMOTE_VIDEO_FAILURE_MESSAGE)
        assert "无法从该远程 URL 解析视频信息" in message
        assert "Invalid data found" in message
    finally:
        rt.stop()
