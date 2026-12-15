"""Publish videos from class notes through the shared scheduler."""

import json
import re
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from urllib.parse import quote

from core.context import require_user_id, validate_user_id
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    FileSpec,
    PhaseDep,
    PhaseRecord,
    SchedulerEngine,
    StepContext,
    StepGroupSpec,
    StepSpec,
    TaskState,
)
from core.settings_spec import SettingsSpec, SettingType

from .agents import SceneAgents
from .lecture_video.service import MEDIA, generate
from .lecture_video.tools import finish_extension, scene_extension
from .log import GenerationLog, capture
from .model import EDITOR_ROLE, MANIM_ROLE, REVIEW_ROLE


@dataclass(frozen=True)
class PublishedLecture:
    id: str
    notes: Path
    output: Path
    run_dir: Path


def _state(record: PhaseRecord | None) -> dict:
    active = record is not None and record.state != TaskState.COMPLETED
    elapsed = None
    progress = None
    status = ""
    if record:
        if record.groups:
            progress = record.groups[0].steps[0].meta.get("progress")
        if active:
            elapsed = max(0, int(time.time() - record.meta["started_at"]))
            if record.state == TaskState.PENDING:
                status = "排队中"
            elif progress is None:
                status = "正在规划"
            elif progress["completed"] >= progress["total"] - 1:
                status = "正在合成"
            else:
                status = "正在渲染"
        elif error := record.meta.get("error"):
            status = error
        elif record.meta.get("cancelled"):
            status = "已取消"
        else:
            warnings = record.meta.get("progress", {}).get("warnings")
            status = (
                f"已完成，有 {int(warnings['completed'])} 条质量提示"
                if warnings
                else "已完成"
            )
    return {
        "active": active,
        "run_id": str(record.meta["started_at"]) if record else None,
        "elapsed_seconds": elapsed,
        "progress": progress,
        "status": status,
    }


class ManimVideoService:
    def __init__(
        self,
        data_dir: Path,
        llm,
        scheduler: SchedulerEngine,
        events,
        agents: SceneAgents,
    ):
        self.agents = agents
        self.data_dir = data_dir.resolve()
        self.llm = llm
        self.scheduler = scheduler
        self.events = events
        self.logs: dict[tuple[str, str], GenerationLog] = {}

    def _root(self, uid: str | None = None) -> Path:
        cur_uid = uid or require_user_id()
        root = self.data_dir / "users" / validate_user_id(cur_uid)
        if root.resolve() != root:
            raise ValueError("Invalid user directory")
        return root

    def lecture(self, lecture_id, uid: str | None = None):
        cur_uid = uid or require_user_id()
        base = self._root(cur_uid)
        match = re.fullmatch(r"class:([A-Za-z0-9_.-]+)", lecture_id)
        if not match or match[1] in {".", ".."}:
            raise ValueError("讲义编号无效．")
        class_id = match[1]
        folder = base / "classes" / class_id
        notes = folder / "phases/note/note_knowledge.md"
        output = folder / "phases/manim"
        run_dir = base / "manim-runs" / "classes" / class_id / "concise"
        if any(path.resolve() != path for path in (notes, output, run_dir)):
            raise ValueError("讲义路径无效．")
        if not notes.is_file() or not notes.stat().st_size:
            raise KeyError("该课次还没有发布知识讲义．")
        return PublishedLecture(lecture_id, notes, output, run_dir)

    def list_lectures(self):
        cur_uid = require_user_id()
        base = self._root(cur_uid)
        records = {
            r.class_id: r
            for r in self.scheduler.user_snapshot(cur_uid).phases
            if r.phase == "manim"
        }
        entries = []
        for path in (base / "classes").glob("*/phases/note/note_knowledge.md"):
            folder = path.parents[2]
            lecture_id = f"class:{folder.name}"
            try:
                lecture = self.lecture(lecture_id, uid=cur_uid)
                stamp = lecture.notes.stat().st_mtime
            except (KeyError, ValueError, OSError):
                continue

            title = folder.name
            try:
                metadata = folder / "meta.json"
                meta = (
                    json.loads(metadata.read_text(encoding="utf-8"))
                    if metadata.is_file(follow_symlinks=False)
                    else {}
                )
                title = (
                    " ".join(
                        str(meta[key])
                        for key in ("course_name", "title")
                        if meta.get(key)
                    )
                    or title
                )
            except (OSError, ValueError, AttributeError):
                pass

            prefix = f"/api/manim/{quote(lecture_id, safe='')}/media"
            label = f"{title}（{folder.name}）" if title != folder.name else title
            entries.append(
                (
                    stamp,
                    {
                        "id": lecture_id,
                        "label": label,
                        **_state(records.get(folder.name)),
                        "video": f"{prefix}/video.mp4"
                        if (lecture.output / "video.mp4").is_file(follow_symlinks=False)
                        else None,
                        "subtitles": f"{prefix}/subtitles.vtt"
                        if (lecture.output / "subtitles.vtt").is_file(
                            follow_symlinks=False
                        )
                        else None,
                    },
                )
            )
        entries.sort(key=lambda item: (-item[0], item[1]["id"]))
        return {"lectures": [item[1] for item in entries]}

    def media(self, lecture_id, name):
        if name not in MEDIA:
            raise KeyError("媒体文件不存在．")
        root = self.lecture(lecture_id).output
        path = root / name
        if not path.is_file(follow_symlinks=False):
            raise KeyError("媒体文件不存在．")
        return path

    def start(self, lecture_id: str) -> dict[str, bool]:
        lecture = self.lecture(lecture_id)
        class_id = lecture.id.removeprefix("class:")
        deps = []
        for record in self.scheduler.user_snapshot().phases:
            if record.class_id == class_id and record.phase == "note":
                if record.state != TaskState.COMPLETED:
                    raise RuntimeError("正在生成笔记．")
                if not record.meta.get("cancelled") and not record.meta.get("failed"):
                    deps.append(PhaseDep(key=record.key))
        self.scheduler.create_phase(
            class_id,
            "manim",
            replace_completed=True,
            depends_on=deps,
            meta={"title": "Manim 视频", "started_at": time.time()},
        )
        return {"ok": True}

    def _quota(self, ctx: StepContext) -> dict[str, int]:
        limits = {pool["id"]: pool["limit"] for pool in self.scheduler.list_pools()}
        slots = max(1, min(limits["llm"], limits["manim"]))
        return {"llm": slots, "manim": slots}

    def build_groups(self, record: PhaseRecord) -> tuple[StepGroupSpec, ...]:
        step = StepSpec(
            "generate",
            partial(self.run, run_id=str(record.meta["started_at"])),
            reads=(FileSpec(phase="note", path="note_knowledge.md"),),
            writes=MEDIA,
            quota_fn=self._quota,
            title="生成视频",
        )
        return (StepGroupSpec("generate", (step,)),)

    def run(self, ctx: StepContext, *, run_id: str) -> None:
        log = GenerationLog(ctx, run_id, self.events)
        self.logs[ctx.user_id, ctx.scope.id] = log
        with capture(log):
            lecture = self.lecture(f"class:{ctx.scope.id}", ctx.user_id)
            generate(ctx, self.llm, lecture.run_dir, self.agents)

    def get_log(self, lecture_id: str, run_id: str, after: int = 0) -> dict:
        uid = require_user_id()
        lecture = self.lecture(lecture_id, uid)
        log = self.logs.get((uid, lecture.id.removeprefix("class:")))
        if log is None or log.run_id != run_id:
            return {"run_id": run_id, "cursor": 0, "blocks": [], "scenes": {}}
        return log.snapshot(after)

    def get_scene_log(
        self, lecture_id: str, scene_id: str, run_id: str, session_id: str
    ) -> dict:
        uid = require_user_id()
        lecture = self.lecture(lecture_id, uid)
        log = self.logs[uid, lecture.id.removeprefix("class:")]
        if log.run_id != run_id:
            raise KeyError(run_id)
        return log.archive(scene_id, session_id)


class ManimVideoPlugin(Plugin):
    id = "manim-video"
    permissions = (
        PermissionSpec("manim_video.lecture.read", "查看讲解视频", Decision.ALLOW),
        PermissionSpec("manim_video.lecture.generate", "生成讲解视频", Decision.ALLOW),
    )
    requires = ("llm", "agent", "settings")
    provides = ("manim-video",)

    def setup(self, ctx: PluginContext) -> None:
        llm = ctx.require("llm")
        llm.register_role(self.id, MANIM_ROLE, "Manim 视频")
        for role, title in (
            (EDITOR_ROLE, "Manim 镜头编辑"),
            (REVIEW_ROLE, "Manim 镜头审阅"),
        ):
            llm.register_role(
                self.id, role, title, input=("text",), default_selector="@manim_video"
            )
        settings = ctx.require("settings")
        settings.register(
            SettingsSpec(
                key="manim.review_max_rounds",
                type=SettingType.INT,
                default=3,
                scope="server",
                group="Manim 视频",
                section="镜头审阅",
                label="审阅轮数上限（轮）",
            )
        )
        agent = ctx.require("agent")
        self.agents = SceneAgents(agent, settings)
        agent.register_extension(self.id, scene_extension(self.agents.lookup))
        agent.register_extension(self.id, finish_extension(self.agents.lookup))
        ctx.scheduler.register_pool(self.id, "manim", "动画渲染", default_limit=2)
        self.service = ManimVideoService(
            ctx.data_dir, llm, ctx.scheduler, ctx.events, self.agents
        )
        ctx.scheduler.register_phase_factory("manim", self.service.build_groups)
        ctx.register_service(self.id, self.service)

    def teardown(self):
        self.agents.close()
        self.agents.agent.unregister_extensions(self.id)
