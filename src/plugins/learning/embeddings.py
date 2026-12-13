from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from math import isfinite
from threading import RLock
from typing import TYPE_CHECKING, Any

import httpx2
import numpy as np
from numpy.typing import NDArray

from core.settings_spec import SettingsSpec, SettingType

if TYPE_CHECKING:
    from core.plugin import PluginContext
    from plugins.settings import SettingsService


_SPECS = (
    SettingsSpec(
        key="learning.embedding_base_url",
        label="向量端点地址（可选）",
        default="",
        group="学情",
        section="向量检索",
        order=0,
        placeholder="http://127.0.0.1:8080/v1",
        description="留空时自动使用关键词子串模糊检索；配置后启用向量与关键词混合检索．",
        scope="server",
    ),
    SettingsSpec(
        key="learning.embedding_model",
        label="模型 ID",
        default="",
        group="学情",
        section="向量检索",
        order=20,
        scope="server",
    ),
    SettingsSpec(
        key="learning.embedding_api_key",
        label="API 密钥（可选）",
        type=SettingType.STRING,
        group="学情",
        section="向量检索",
        order=10,
        secret=True,
        description="向量端点的 API 密钥．无需鉴权时留空．",
        scope="server",
    ),
)


class EmbeddingError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class EmbeddingConfig:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    model: str
    vectors: NDArray[np.float32]


class EmbeddingSettings:
    def __init__(self, ctx: PluginContext) -> None:
        self._service: SettingsService = ctx.require("settings")
        self._lock = RLock()
        for spec in _SPECS:
            self._service.register(spec, plugin_id=ctx.plugin_id)

    def optional_snapshot(self) -> EmbeddingConfig | None:
        with self._lock:
            config = self._read()
        if not config.base_url or not config.model:
            return None
        return config

    def snapshot(self) -> EmbeddingConfig:
        config = self.optional_snapshot()
        if config is None:
            raise EmbeddingError("请在设置的学情分区填写向量端点地址和模型 ID．")
        return config

    def _read(self) -> EmbeddingConfig:
        base_url = self._service.get("learning.embedding_base_url")
        return EmbeddingConfig(
            base_url,
            self._service.get("learning.embedding_model"),
            self._service.get("learning.embedding_api_key"),
        )


class EmbeddingClient:
    def __init__(self, *, transport: httpx2.BaseTransport | None = None) -> None:
        self._http = httpx2.Client(
            timeout=60.0,
            transport=transport,
            follow_redirects=False,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; Google-Agent; "
                    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
                )
            },
        )

    def close(self) -> None:
        self._http.close()

    def embed(self, config: EmbeddingConfig, texts: Sequence[str]) -> EmbeddingBatch:
        if len(texts) == 0:
            raise EmbeddingError("请输入要转换为向量的文本．")
        try:
            response = self._http.post(
                f"{config.base_url.rstrip('/')}/embeddings",
                json={
                    "model": config.model,
                    "input": texts,
                    "encoding_format": "float",
                },
                headers=(
                    {"Authorization": f"Bearer {config.api_key}"}
                    if config.api_key
                    else None
                ),
            )
        except httpx2.RequestError:
            raise EmbeddingError("无法连接向量端点．") from None
        if not response.is_success:
            raise EmbeddingError(f"向量端点返回 HTTP {response.status_code}．")
        try:
            return _decode_batch(response.json(), len(texts))
        except (TypeError, ValueError, OverflowError):
            raise EmbeddingError("向量端点返回的数据不符合 OpenAI 兼容接口．") from None


def _decode_batch(payload: Any, size: int) -> EmbeddingBatch:
    if not isinstance(payload, dict):
        raise TypeError
    model = payload.get("model")
    data = payload.get("data")
    if (
        not isinstance(model, str)
        or not model.strip()
        or not isinstance(data, list)
        or len(data) != size
    ):
        raise ValueError
    seen = set()
    vectors = None
    for item in data:
        if not isinstance(item, dict):
            raise TypeError
        index, values = item.get("index"), item.get("embedding")
        if type(index) is not int or not 0 <= index < size or index in seen:
            raise ValueError
        if (
            not isinstance(values, list)
            or not values
            or any(type(value) not in (int, float) for value in values)
        ):
            raise ValueError
        row = np.array(values, dtype=np.float64)
        scale = max(row.max(), -row.min())
        if not scale or not isfinite(scale):
            raise ValueError
        if vectors is None:
            vectors = np.empty((size, row.size), dtype=np.float32)
        elif row.size != vectors.shape[1]:
            raise ValueError
        row /= scale
        row /= np.linalg.norm(row)
        vectors[index] = row
        seen.add(index)
    assert vectors is not None
    return EmbeddingBatch(model, vectors)
