from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.runtime import build_runtime
from core.scheduler.models import ProcessError
from plugins.builtin import builtin_plugins
from plugins.input.media_cache import MediaCache
from plugins.input.remote_url import validate_remote_media_url
from tests.support import seed_authenticated_client


def test_validate_remote_media_url_rejects_streaming_pages_and_allows_direct_files():
    for url in (
        "https://www.bilibili.com/video/BV1xx411c7mD/",
        "https://b23.tv/abc123",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
    ):
        with pytest.raises(ValueError) as exc_info:
            validate_remote_media_url(url)
        message = str(exc_info.value)
        assert "视频文件直链" in message
        assert "Bilibili" in message

    validate_remote_media_url("https://example.com/lecture.mp4")
    validate_remote_media_url("https://cdn.example.com/live/stream.m3u8?token=1")


def test_prepare_manual_rejects_streaming_webpage_url(tmp_path):
    cfg = AppConfig(data_dir=tmp_path, cookie_secure=False)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    try:
        client = TestClient(create_app(rt))
        seed_authenticated_client(rt, client, user_id="u-remote")
        response = client.post(
            "/api/prepare/manual",
            json={
                "source": "https://www.bilibili.com/video/BV1xx411c7mD/",
                "title": "B站课程",
                "kind": "recording",
                "auto_note": False,
            },
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "视频文件直链" in detail
        assert "Bilibili" in detail
    finally:
        rt.stop()


def test_media_cache_rejects_html_webpage_response(tmp_path):
    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}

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
        assert "网页内容而非视频文件" in message
        assert "视频文件直链" in message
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
        assert "无法从该远程 URL 解析视频信息" in message
        assert "视频文件直链" in message
    finally:
        rt.stop()
