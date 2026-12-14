from __future__ import annotations

import json
from pathlib import Path

import httpx2
import numpy as np
import pytest

from config import load_config
from core.plugin import Plugin, PluginContext
from core.runtime import build_runtime
from plugins.learning.embeddings import (
    EmbeddingClient,
    EmbeddingConfig,
    EmbeddingError,
    EmbeddingSettings,
)
from plugins.settings import SettingsPlugin


class EmbeddingHarness(Plugin):
    id = "learning"
    requires = ("settings",)

    def setup(self, ctx: PluginContext) -> None:
        self.settings = EmbeddingSettings(ctx)


@pytest.fixture
def configured_app(tmp_path: Path):
    plugin = EmbeddingHarness()
    runtime = build_runtime(
        load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml"),
        plugins=[SettingsPlugin(), plugin],
    )
    runtime.start()
    try:
        yield runtime, plugin.settings
    finally:
        runtime.stop()


def _item(index, vector):
    return {"index": index, "embedding": vector}


def test_embeddings_restore_input_order() -> None:
    texts = [" 二分查找 ", "integration by parts", "条件概率"]

    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert str(request.url) == "http://encoder.test/api/v1/embeddings"
        assert request.headers["authorization"] == "Bearer local-key"
        assert json.loads(request.content) == {
            "model": "custom/model:2026",
            "input": texts,
            "encoding_format": "float",
        }
        return httpx2.Response(
            200,
            json={
                "model": "served-model",
                "data": [_item(2, [-3, 4]), _item(0, [0, 10]), _item(1, [1e300, 0])],
            },
        )

    client = EmbeddingClient(transport=httpx2.MockTransport(respond))
    try:
        config = EmbeddingConfig(
            "http://encoder.test/api/v1/", "custom/model:2026", "local-key"
        )
        batch = client.embed(config, texts)
    finally:
        client.close()
    assert batch.model == "served-model"
    assert batch.vectors.dtype == np.float32
    np.testing.assert_allclose(batch.vectors, [[0, 1], [1, 0], [-0.6, 0.8]])


@pytest.mark.parametrize(
    "data",
    [
        pytest.param([_item(0, [1, 0])], id="missing"),
        pytest.param([_item(0, [1, 0]), _item(0, [0, 1])], id="duplicate"),
        pytest.param([_item(0, [1, 0]), _item(2, [0, 1])], id="out-of-range"),
        pytest.param([_item(0, [1, 0]), _item(True, [0, 1])], id="boolean-index"),
        pytest.param([_item(0, [1, 0]), _item(1, [1])], id="dimension"),
        pytest.param([_item(0, []), _item(1, [])], id="empty-vector"),
        pytest.param([_item(0, [1, 0]), _item(1, [0, 0])], id="zero-vector"),
        pytest.param([_item(0, [1, 0]), _item(1, [float("inf"), 1])], id="nonfinite"),
        pytest.param([_item(0, [1, 0]), _item(1, ["0", 1])], id="string-number"),
    ],
)
def test_malformed_batch_is_an_error(data) -> None:
    def respond(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200, content=json.dumps({"model": "serve", "data": data})
        )

    client = EmbeddingClient(transport=httpx2.MockTransport(respond))
    try:
        with pytest.raises(EmbeddingError):
            client.embed(
                EmbeddingConfig("https://encoder.test/v1", "test"), ["one", "two"]
            )
    finally:
        client.close()


@pytest.mark.parametrize("status", [307, 401])
def test_http_error_no_leak_or_redirect(status: int) -> None:
    visited = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        visited.append(request.url.host)
        return httpx2.Response(
            status,
            headers={"Location": "https://other.test/embeddings"},
            json={"error": "echoed-secret"},
        )

    client = EmbeddingClient(transport=httpx2.MockTransport(respond))
    try:
        with pytest.raises(EmbeddingError) as error:
            client.embed(
                EmbeddingConfig("https://encoder.test/v1", "test", "echoed-secret"),
                ["q"],
            )
    finally:
        client.close()
    assert "echoed-secret" not in str(error.value)
    assert visited == ["encoder.test"]


def test_embedding_settings_are_editable_through_settings_api(configured_app):
    runtime, settings = configured_app
    service = runtime.services.require("settings")
    with pytest.raises(EmbeddingError):
        settings.snapshot()
    service.update_values(
        {
            "learning.embedding_base_url": "https://encoder.test/v1",
            "learning.embedding_model": "encoder",
            "learning.embedding_api_key": "key",
        }
    )
    assert settings.snapshot() == EmbeddingConfig(
        "https://encoder.test/v1", "encoder", "key"
    )
    service.update_values(
        {
            "learning.embedding_base_url": "https://other.test/v1",
            "learning.embedding_api_key": "other-key",
        }
    )
    assert settings.snapshot() == EmbeddingConfig(
        "https://other.test/v1", "encoder", "other-key"
    )
