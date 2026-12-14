"""Adapt lecture-video generation to the application's configured Manim role."""

from contextlib import nullcontext
from uuid import uuid4

from core.agent_types import IPCMethod

from .lecture_video.llm import GenerationTimeout, Settings

MANIM_REQUEST_TIMEOUT = 600
MANIM_ROLE = "manim_video"


def configured_model(llm, *, request_scope=None):
    """Resolve once for cache identity, while the runtime owns all credentials."""
    catalog = llm.call(IPCMethod.CATALOG)
    selection = catalog.get("roles", {}).get(MANIM_ROLE)
    if not selection:
        error = catalog.get("role_errors", {}).get(MANIM_ROLE, {}).get("error")
        raise RuntimeError(error or "请在「设置 → LLM」配置 Manim 视频角色。")

    provider = next(
        (
            entry
            for entry in catalog["providers"]
            if entry["id"] == selection["provider"]
        ),
        {},
    )
    if not provider.get("configured"):
        raise RuntimeError("请在「设置 → 模型」配置 Manim 视频所用服务商的凭据。")
    model = next(m for m in provider["models"] if m["id"] == selection["model"])
    qualified = f"{provider['id']}/{model['id']}"
    effort = selection.get("thinkingLevel")
    supports_images = "image" in model.get("input", ())

    def request(payload, *, timeout):
        messages = payload["messages"]
        if not supports_images and any(
            part["type"] == "image_url"
            for message in messages
            if isinstance(message["content"], list)
            for part in message["content"]
        ):
            raise RuntimeError("Manim 视频角色选择的模型仅支持文本，无法审核渲染截图。")
        limit = payload["max_tokens"]
        request_id = f"manim-{uuid4().hex}"
        with request_scope(request_id) if request_scope else nullcontext():
            reply = llm.call(
                IPCMethod.GENERATE,
                role=MANIM_ROLE,
                session_id=request_id,
                messages=messages,
                max_tokens=min(limit, model.get("maxTokens") or limit),
                timeout_ms=timeout * 1000,
                expected_model=qualified,
                expected_reasoning=effort,
            )
        if error := reply.get("error"):
            if isinstance(error, dict):
                if error.get("code") == "generation_timeout":
                    raise GenerationTimeout(timeout)
                error = error.get("message") or error.get("code") or error
            raise RuntimeError(str(error))
        return {
            "usage": reply.get("usage", {}),
            "choices": [
                {
                    "finish_reason": reply["finish_reason"],
                    "message": {"content": reply.get("content")},
                }
            ],
        }

    return Settings(
        base_url=provider["baseUrl"],
        model=qualified,
        reasoning_effort=effort,
        timeout=MANIM_REQUEST_TIMEOUT,
    ), request
