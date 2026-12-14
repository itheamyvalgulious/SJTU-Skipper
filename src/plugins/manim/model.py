"""Generate Manim content through the application's configured model role."""

from __future__ import annotations

import base64
import json
from concurrent.futures import CancelledError
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from core.agent_types import (
    FinishReason,
    GenerationErrorCode,
    IPCMethod,
    RuntimeFrameType,
)
from core.scheduler import StepOutcome

from .log import activity

if TYPE_CHECKING:
    from core.scheduler import StepContext

    from .log import LogBlock

MANIM_REQUEST_TIMEOUT = 600
MANIM_ROLE = "manim_video"
_INITIAL_TOKENS = 65_536
_MAX_REQUEST_BYTES = 47 * 1024 * 1024


class _TokenLimit(RuntimeError):
    """The runtime truncated the reply at the requested output limit."""


def configured_model(llm, ctx: StepContext) -> VideoModel:
    """Resolve the execution catalog once. The runtime retains all credentials."""
    if ctx.is_cancelled():
        raise CancelledError
    catalog = llm.call(IPCMethod.CATALOG)
    selection = catalog.get("roles", {}).get(MANIM_ROLE)
    if not selection:
        error = catalog.get("role_errors", {}).get(MANIM_ROLE, {}).get("error")
        raise RuntimeError(error or "请在「设置 → 模型」配置 Manim 视频角色．")

    provider = next(
        (p for p in catalog["providers"] if p["id"] == selection["provider"]), None
    )
    if not provider or not provider.get("configured"):
        raise RuntimeError("请在「设置 → 模型」配置 Manim 视频所用服务商的凭据．")
    model = next((m for m in provider["models"] if m["id"] == selection["model"]), None)
    if not model:
        raise RuntimeError(
            "所选模型不可用．请在「设置 → 模型」重新选择 Manim 视频模型．"
        )
    return VideoModel(
        llm,
        ctx,
        model=f"{provider['id']}/{model['id']}",
        endpoint=provider["baseUrl"],
        api=provider.get("api"),
        reasoning=selection.get("thinkingLevel"),
        max_tokens=model.get("maxTokens") or _INITIAL_TOKENS,
        supports_images="image" in (model.get("input") or ()),
    )


@dataclass(frozen=True, slots=True)
class VideoModel:
    _llm: Any
    _ctx: StepContext
    model: str
    endpoint: str
    api: str | None
    reasoning: str | None
    max_tokens: int
    supports_images: bool

    @property
    def identity(self) -> dict:
        return {
            "model": self.model,
            "endpoint": self.endpoint,
            "api": self.api,
            "reasoning": self.reasoning,
            "max_tokens": self.max_tokens,
            "supports_images": self.supports_images,
        }

    def generate(
        self, stage: str, system: str, data: dict, *, images: tuple[bytes, ...] = ()
    ) -> str:
        if self._ctx.is_cancelled():
            raise CancelledError
        if images and not self.supports_images:
            raise RuntimeError("所选模型仅支持文本，无法审核渲染截图．")
        messages = _messages(system, data, images)
        limit = min(_INITIAL_TOKENS, self.max_tokens)
        timeouts = 0
        while True:
            try:
                with activity(stage, model=True) as block:
                    reply = self._request(messages, limit, block)
                    content = self._content(reply, stage, limit, block)
                    block.finish(content)
                    return content
            except TimeoutError as exc:
                timeouts += 1
                if timeouts == 3:
                    raise TimeoutError(
                        f"{stage} 阶段的模型请求累计超时 3 次．请重试．"
                    ) from exc
                if self._ctx.cancel_event.wait(timeouts):
                    raise CancelledError from exc
                self._ctx.report_outcome(StepOutcome.RETRY, reason="timeout")
            except _TokenLimit:
                limit = self.max_tokens
                self._ctx.report_outcome(StepOutcome.RETRY, reason="token_limit")

    def _content(self, reply: dict, stage: str, limit: int, block: LogBlock) -> str:
        error = reply.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        reason = reply.get("finish_reason")
        if code == GenerationErrorCode.TOKEN_LIMIT or (
            not error and reason == FinishReason.LENGTH
        ):
            block.diagnostic = f"模型回复达到 {limit} 个令牌的上限．"
            if limit < self.max_tokens:
                raise _TokenLimit(block.diagnostic)
            raise RuntimeError(
                f"{stage} 阶段的模型回复达到 {limit} 个令牌的上限．请换用输出上限更高的模型．"
            )
        if error:
            if isinstance(error, dict):
                error = error.get("message") or code or "模型请求失败．请重试．"
            raise RuntimeError(str(error))
        content = reply.get("content")
        if (
            reason != FinishReason.STOP
            or not isinstance(content, str)
            or not content.strip()
        ):
            block.diagnostic = "模型回复不完整．"
            raise RuntimeError(f"{stage} 阶段未收到完整的模型回复．请重试．")
        return content

    def _request(self, messages: list[dict], limit: int, block: LogBlock) -> dict:
        ctx = self._ctx
        request_id = f"manim-{uuid4().hex}"

        def cancel():
            self._llm.cancel(request_id)

        def on_sent():
            # Cancellation during routing can precede the runtime's request registration.
            if ctx.is_cancelled():
                cancel()

        remove = ctx.on_cancel(cancel)
        try:
            if ctx.is_cancelled():
                raise CancelledError
            frames = self._llm.stream(
                IPCMethod.GENERATE,
                role=MANIM_ROLE,
                session_id=request_id,
                class_id=ctx.class_id,
                messages=messages,
                max_tokens=limit,
                timeout_ms=MANIM_REQUEST_TIMEOUT * 1000,
                expected_model=self.model,
                expected_reasoning=self.reasoning,
                on_sent=on_sent,
            )
            reply = None
            for frame in frames:
                if ctx.is_cancelled():
                    raise CancelledError
                if frame["type"] == RuntimeFrameType.RESULT:
                    reply = frame["result"]
                    break
                if (
                    frame["type"] == RuntimeFrameType.EVENT
                    and frame["name"] == "llm.delta"
                ):
                    block.append(frame["data"]["text"])
        except (RuntimeError, OSError) as exc:
            if ctx.is_cancelled():
                raise CancelledError from exc
            if isinstance(exc, TimeoutError):
                block.diagnostic = "模型请求超时．"
            raise
        finally:
            remove()
        if ctx.is_cancelled():
            raise CancelledError
        if reply is None:
            block.diagnostic = "模型流缺少最终结果．"
            raise RuntimeError(block.diagnostic)
        error = reply.get("error")
        if isinstance(error, dict) and error.get("code") == "generation_timeout":
            block.diagnostic = "模型请求超时．"
            if error.get("retryable", True):
                raise TimeoutError
        return reply


def _messages(system: str, data: dict, images: tuple[bytes, ...]) -> list[dict]:
    text = json.dumps(data, ensure_ascii=False)
    # Check the encoded size before allocating the base64 strings.
    size = len(system.encode()) + len(text.encode())
    size += sum(4 * ((len(image) + 2) // 3) for image in images)
    if size > _MAX_REQUEST_BYTES:
        raise ValueError("模型请求超过 47 MiB．请减少讲义内容或截图数量．")
    user: dict = {"role": "user", "content": text}
    if images:
        blocks: list[dict] = [{"type": "text", "text": text}]
        for image in images:
            if not image.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("审核截图必须使用 PNG 格式．")
            url = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
            blocks.append(
                {"type": "image_url", "image_url": {"url": url, "detail": "high"}}
            )
        user["content"] = blocks
    return [{"role": "system", "content": system}, user]
