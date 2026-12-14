from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import load_config
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from tests.support import FakeLLM, seed_authenticated_client


@pytest.fixture
def client(tmp_path):
    cfg = load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml")
    cfg.cookie_secure = False
    runtime = build_runtime(cfg, plugins=builtin_plugins(cfg), llm=FakeLLM())
    with TestClient(create_app(runtime)) as test_client:
        seed_authenticated_client(runtime, test_client)
        yield test_client, cfg


def test_media_relay_rejects_foreign_hosts(client) -> None:
    test_client, _cfg = client
    assert (
        test_client.get(
            "/api/media", params={"src": "https://example.com/a.mp4"}
        ).status_code
        == 400
    )
    assert (
        test_client.get(
            "/api/media", params={"src": "ftp://live.sjtu.edu.cn/a.mp4"}
        ).status_code
        == 400
    )


def test_media_relay_forwards_range(tmp_path: Path) -> None:
    cfg = load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml")
    cfg.cookie_secure = False
    runtime = build_runtime(cfg, plugins=builtin_plugins(cfg), llm=FakeLLM())
    app = create_app(runtime)
    seen: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["range"] = request.headers.get("range")
        seen["url"] = str(request.url)
        return httpx2.Response(
            206,
            headers={
                "content-type": "video/mp4",
                "content-range": "bytes 0-3/100",
                "content-length": "4",
            },
            content=b"JUNK",
        )

    with TestClient(app) as test_client:
        seed_authenticated_client(runtime, test_client)
        test_client.app.state.media_client = httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler)
        )
        response = test_client.get(
            "/api/media",
            params={"src": "https://live.sjtu.edu.cn/record/a.mp4"},
            headers={"Range": "bytes=0-3"},
        )
    assert response.status_code == 206
    assert response.content == b"JUNK"
    assert response.headers["content-range"] == "bytes 0-3/100"
    assert seen["range"] == "bytes=0-3"
    assert seen["url"] == "https://live.sjtu.edu.cn/record/a.mp4"
