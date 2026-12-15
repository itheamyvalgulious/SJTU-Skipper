import json
import subprocess
from collections.abc import Callable
from concurrent.futures import CancelledError
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock

from core.agent_extensions import (
    AgentCompletionHook,
    AgentExtension,
    AgentExtensionTool,
)
from core.scheduler import StepContext
from core.video_frames import video_frame_tool

from ..log import activity
from ..model import EDITOR_ROLE, REVIEW_ROLE
from .contracts import parse_timing
from .frames import resolve_preview
from .scene import SectionError, _render, check_code, code_error_details
from .storage import digest, read


def reply(**data):
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "details": data,
        "isError": not data["ok"],
    }


def error(code, diagnostic):
    return reply(ok=False, code=code, diagnostic=diagnostic[-6000:])


class SceneTools:
    def __init__(
        self, ctx: StepContext, directory: Path, environment: list, roles: dict
    ):
        self.ctx = ctx
        self.directory = directory
        self.environment = environment
        self.roles = roles
        self.context = copy_context()
        self.lock = Lock()
        self.closed = Event()
        self.previews = {}
        self.final = None

    def cancelled(self):
        return self.closed.is_set() or self.ctx.is_cancelled()

    def close(self):
        self.closed.set()
        with self.lock:
            self.previews.clear()

    def invoke(self, handler, call):
        with self.lock:
            if self.cancelled():
                raise CancelledError
            result = self.context.copy().run(handler, call)
            if self.cancelled():
                raise CancelledError
            return result

    def revision(self, workspace):
        code = read(workspace["scene.py"])
        timing = read(workspace["timing.md"])
        return digest([code, timing, self.environment]), code, timing

    def render(self, call, *, preview=True):
        if preview and call["parameters"] != {}:
            return error("invalid_arguments", "render_manim 不接受参数．")
        try:
            revision, code, timing = self.revision(call["workspace"])
        except (KeyError, FileNotFoundError):
            return error("invalid_arguments", "缺少 scene.py 或 timing.md．")
        if not preview and revision not in self.previews:
            return error("invalid_code", "先调用 render_manim 检查当前版本．")
        try:
            sections = parse_timing(timing)["sections"]
        except ValueError as exc:
            return error("invalid_timing", str(exc))
        try:
            with activity("code-check"):
                check_code(code, [s["id"] for s in sections])
        except (SyntaxError, ValueError) as exc:
            return error("invalid_code", code_error_details(exc))
        if preview:
            self.previews.pop(revision, None)
        try:
            cues, _ = _render(
                self.directory / "renders" / revision,
                code,
                sections,
                self.environment,
                preview,
                self.ctx,
                cancelled=self.cancelled,
            )
        except SectionError as exc:
            return error("invalid_sections", str(exc))
        except ValueError as exc:
            return error("render_failed", str(exc))
        except subprocess.TimeoutExpired:
            if not preview:
                raise
            return error("timeout", "渲染超时．")
        if not preview:
            self.final = (revision, cues)
            return None
        self.previews[revision] = cues
        return reply(
            ok=True,
            revision=revision,
            video_number=1,
            duration_ms=round(cues[-1]["end"] * 1000),
            sections=[
                {
                    "section_id": s["id"],
                    "start_ms": round(c["start"] * 1000),
                    "end_ms": round(c["end"] * 1000),
                    "screen": c["screen"],
                }
                for c, s in zip(cues, sections, strict=True)
            ],
        )

    def resolve(self, call, video_number, timestamp_ms):
        if not self.roles[call["role"]]["supports_images"]:
            raise ValueError("模型不支持图像输入．")
        try:
            revision, _, _ = self.revision(call["workspace"])
            cues = self.previews[revision]
        except (KeyError, FileNotFoundError) as exc:
            raise ValueError("先调用 render_manim 检查当前版本．") from exc
        return resolve_preview(cues, video_number, timestamp_ms)

    def verify(self, call):
        result = self.render(call, preview=False)
        if result:
            return {"continue": result["content"][0]["text"]}


def scene_extension(lookup: Callable[[str], SceneTools | None]) -> AgentExtension:
    def dispatch(handler):
        def run(call):
            state = lookup(call["owner_session_id"])
            if not state or state.closed.is_set():
                return error("invalid_arguments", "镜头会话不可用．")
            return state.invoke(lambda c: handler(state, c), call)

        return run

    frame = video_frame_tool(
        lambda call, n, t: call["scene_tools"].resolve(call, n, t),
        description="查看当前镜头的预览帧．video_number 固定为 1，timestamp_ms 从镜头起点计算．",
    )
    return AgentExtension(
        id="manim_scene",
        roles=(EDITOR_ROLE, REVIEW_ROLE),
        tools=(
            AgentExtensionTool(
                name="render_manim",
                description="渲染工作区中的镜头预览，返回分节时间和字幕．",
                parameters={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
                handler=dispatch(SceneTools.render),
            ),
            replace(
                frame,
                handler=dispatch(
                    lambda state, call: frame.handler(dict(call, scene_tools=state))
                ),
            ),
        ),
    )


def finish_extension(lookup):
    def verify(call):
        state = lookup(call["owner_session_id"])
        if not state:
            raise CancelledError
        return state.invoke(state.verify, call)

    return AgentExtension(
        id="manim_finish",
        roles=(EDITOR_ROLE,),
        completion_hooks=(AgentCompletionHook(id="verify", handler=verify),),
    )
