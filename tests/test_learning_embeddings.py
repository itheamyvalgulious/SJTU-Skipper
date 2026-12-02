from __future__ import annotations

import json
from pathlib import Path

import httpx2
import numpy as np
import pytest

from config import load_config
from core.plugin import Plugin, PluginContext
from core.runtime import build_runtime
from core.settings_spec import SECRET_MASK
from plugins.learning.embeddings import (
    API_KEY,
    BASE_URL,
    MODEL,
    SAVE_ACTION,
    EmbeddingClient,
    EmbeddingConfig,
    EmbeddingError,
    EmbeddingSettings,
)
from plugins.settings import SettingsPlugin, SettingsStore


class EmbeddingHarness(Plugin):
    id = "learning"
    requires = ("settings",)

    def setup(self, ctx: PluginContext) -> None:
        self.settings = EmbeddingSettings(ctx)


@pytest.fixture
def configured_app(tmp_path: Path):
    plugin = EmbeddingHarness()
    runtime = build_runtime(
        load_config(data_dir=tmp_path), plugins=[SettingsPlugin(), plugin]
    )
    runtime.start()
    try:
        yield runtime, plugin.settings
    finally:
        runtime.stop()


def test_endpoint_change_discards_key(configured_app, tmp_path: Path) -> None:
    runtime, settings = configured_app
    service = runtime.services.require("settings")
    path = tmp_path / "settings.json"
    key_changes = []
    observed_configurations = []

    def observe(event) -> None:
        if event.get("key") == API_KEY:
            key_changes.append(dict(event.payload))
        if event.get("key") == BASE_URL:
            observed_configurations.append(settings.snapshot())

    runtime.bus.on("settings.changed", observe)

    def save(url: str, model: str, key: str = "") -> None:
        result = runtime.ui.dispatch_action(
            SAVE_ACTION, {"values": {BASE_URL: url, MODEL: model, API_KEY: key}}
        )
        assert result.ok, result.message
        assert runtime.bus.flush()

    with pytest.raises(EmbeddingError, match="请在设置的学情分区填写"):
        settings.snapshot()
    assert not path.exists()
    first = "https://encoder.test/v1"
    other = "https://encoder.test/other/v1"
    save(f"{first}/", "vendor/first", "first-key")
    save("https://ENCODER.test/v1/", "vendor/second", SECRET_MASK)
    save(first, "vendor/second")
    protected = runtime.ui.dispatch_action(
        "settings.save",
        {"values": {BASE_URL: other, MODEL: "other", API_KEY: "ignored"}},
    )
    assert protected.ok
    assert settings.snapshot() == EmbeddingConfig(first, "vendor/second", "first-key")
    assert service.all(public=True)[API_KEY] == SECRET_MASK
    assert "first-key" not in json.dumps(settings.render())

    calls = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        calls.append((str(request.url), request.headers.get("authorization")))
        return httpx2.Response(200, json={"model": "served", "data": [_item(0, [1])]})

    client = EmbeddingClient(transport=httpx2.MockTransport(respond))
    original = settings.snapshot()
    try:
        client.embed(original, ["二分查找"])
        save(other, "vendor/second")
        client.embed(settings.snapshot(), ["二分查找"])
        assert SettingsStore(path).get(BASE_URL) == other
        assert not SettingsStore(path).get(API_KEY)
        save(first, "vendor/second")
        client.embed(settings.snapshot(), ["二分查找"])
        save(other, "vendor/third", "other-key")
        client.embed(settings.snapshot(), ["二分查找"])
        client.embed(original, ["二分查找"])
        assert runtime.ui.dispatch_action("settings.clear_secret", {"key": API_KEY}).ok
        assert runtime.bus.flush()
        client.embed(settings.snapshot(), ["二分查找"])
    finally:
        client.close()

    assert calls == [
        (f"{first}/embeddings", "Bearer first-key"),
        (f"{other}/embeddings", None),
        (f"{first}/embeddings", None),
        (f"{other}/embeddings", "Bearer other-key"),
        (f"{first}/embeddings", "Bearer first-key"),
        (f"{other}/embeddings", None),
    ]
    assert observed_configurations == [
        EmbeddingConfig(first, "vendor/first", "first-key"),
        EmbeddingConfig(other, "vendor/second"),
        EmbeddingConfig(first, "vendor/second"),
        EmbeddingConfig(other, "vendor/third", "other-key"),
    ]
    assert [(change["old"], change["new"]) for change in key_changes] == [
        ("", SECRET_MASK),
        (SECRET_MASK, ""),
        ("", SECRET_MASK),
        (SECRET_MASK, ""),
    ]


def test_invalid_address_preserves_settings(configured_app) -> None:
    runtime, settings = configured_app
    initial = {
        BASE_URL: "https://encoder.test/v1",
        MODEL: "encoder",
        API_KEY: "good-key",
    }
    assert runtime.ui.dispatch_action(SAVE_ACTION, initial).ok
    bad_url = "https://user:hidden-key@encoder.test/v1"
    result = runtime.ui.dispatch_action(
        SAVE_ACTION, {BASE_URL: bad_url, MODEL: "other"}
    )
    assert not result.ok
    assert "hidden-key" not in result.message
    assert settings.snapshot() == EmbeddingConfig(
        "https://encoder.test/v1", "encoder", "good-key"
    )


def test_key_remains_bound_to_saved_address(configured_app) -> None:
    runtime, settings = configured_app
    first = "https://encoder.test/v1"
    other = "https://encoder.test/v2"
    values = {BASE_URL: first, MODEL: "encoder", API_KEY: "first-key"}
    assert runtime.ui.dispatch_action(SAVE_ACTION, values).ok
    # The settings store can outlive the learning plugin's save action.
    runtime.services.require("settings").set(BASE_URL, other)
    assert settings.snapshot() == EmbeddingConfig(other, "encoder")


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
        with pytest.raises(EmbeddingError, match="数据不符合"):
            client.embed(
                EmbeddingConfig("https://encoder.test/v1", "test"), ["one", "two"]
            )
    finally:
        client.close()


@pytest.mark.parametrize("status", [307, 401])
def test_http_error_hides_body_and_does_not_redirect(status: int) -> None:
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
        with pytest.raises(EmbeddingError, match=f"HTTP {status}") as error:
            client.embed(
                EmbeddingConfig("https://encoder.test/v1", "test", "echoed-secret"),
                ["q"],
            )
    finally:
        client.close()
    assert "echoed-secret" not in str(error.value)
    assert visited == ["encoder.test"]
