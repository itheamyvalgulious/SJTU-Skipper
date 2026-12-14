"""The Manim service for published class notes."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic
from urllib.parse import quote

from core.context import require_user_id, user_context, validate_user_id
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext

from .lecture_video.progress import observe_stages
from .lecture_video.service import generate_concise
from .model import MANIM_ROLE, configured_model

log = logging.getLogger(__name__)
_MEDIA = {"video.mp4", "subtitles.vtt"}


@dataclass(frozen=True)
class PublishedLecture:
    id: str
    notes: Path
    output: Path
    run_dir: Path


class ManimVideoService:
    def __init__(self, data_dir, llm):
        self.data_dir = data_dir.resolve()
        self.llm = llm
        self.lock = Lock()
        self._active_by_user = {}
        self._started_by_user = {}
        self._status_by_user = {}

    def _root(self, uid: str | None = None) -> Path:
        cur_uid = uid or require_user_id()
        return (self.data_dir / "users" / validate_user_id(cur_uid)).resolve()

    def lecture(self, lecture_id, uid: str | None = None):
        cur_uid = uid or require_user_id()
        base = self._root(cur_uid)
        match = re.fullmatch(r"class:([A-Za-z0-9_.-]+)", lecture_id)
        if not match or match[1] in {".", ".."}:
            raise ValueError("讲义编号无效。")
        class_id = match[1]
        folder = base / "classes" / class_id
        notes = (folder / "phases/note/note_knowledge.md").resolve()
        output = (folder / "phases/manim").resolve()
        if not notes.is_relative_to(folder) or not output.is_relative_to(folder):
            raise ValueError("讲义路径无效。")
        if not notes.is_file() or not notes.stat().st_size:
            raise KeyError("该课次还没有发布知识讲义。")
        run_dir = base / "manim-runs" / "classes" / class_id / "concise"
        return PublishedLecture(lecture_id, notes, output, run_dir)

    def list_lectures(self):
        cur_uid = require_user_id()
        base = self._root(cur_uid)
        with self.lock:
            active = self._active_by_user.get(cur_uid)
            statuses = dict(self._status_by_user.get(cur_uid, {}))
            started_at = self._started_by_user.get(cur_uid, 0.0)
            elapsed = int(monotonic() - started_at) if active else None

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
                meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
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
                        "status": statuses.get(lecture_id, ""),
                        "video": f"{prefix}/video.mp4"
                        if (lecture.output / "video.mp4").is_file()
                        else None,
                        "subtitles": f"{prefix}/subtitles.vtt"
                        if (lecture.output / "subtitles.vtt").is_file()
                        else None,
                    },
                )
            )

        entries.sort(key=lambda item: (-item[0], item[1]["id"]))
        return {
            "lectures": [item[1] for item in entries],
            "active": active,
            "elapsed_seconds": elapsed,
        }

    def media(self, lecture_id, name):
        if name not in _MEDIA:
            raise KeyError("媒体文件不存在。")
        root = self.lecture(lecture_id).output
        path = (root / name).resolve()
        if path.parent != root or not path.is_file():
            raise KeyError("媒体文件不存在。")
        return path

    def start(self, lecture_id):
        cur_uid = require_user_id()
        lecture = self.lecture(lecture_id, uid=cur_uid)
        with self.lock:
            if self._active_by_user.get(cur_uid) is not None:
                raise RuntimeError("已有 Manim 任务正在生成。")
            self._active_by_user[cur_uid] = lecture.id
            self._started_by_user[cur_uid] = monotonic()
            self._status_by_user.setdefault(cur_uid, {})[lecture.id] = (
                "正在检查模型和渲染环境"
            )
        Thread(
            target=self.generate,
            args=(lecture, cur_uid),
            name="manim-video",
            daemon=True,
        ).start()
        return {"ok": True}

    def update_stage(self, uid, lecture_id, stage):
        with self.lock:
            self._status_by_user.setdefault(uid, {})[lecture_id] = stage

    def generate(self, lecture, uid: str | None = None):
        cur_uid = uid or require_user_id()
        lecture_id = lecture.id
        message = "视频生成中断。"
        try:
            with user_context(cur_uid):
                settings, transport = configured_model(self.llm)
                with observe_stages(
                    lambda stage: self.update_stage(cur_uid, lecture_id, stage)
                ):
                    result = generate_concise(
                        lecture.notes,
                        lecture.run_dir,
                        settings=replace(settings, workers="all"),
                        transport=transport,
                    )
            if result["status"] == "failed":
                message = result["error"]
            else:
                self.update_stage(cur_uid, lecture_id, "发布成片与字幕")
                public = lecture.output
                public.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=public) as directory:
                    scratch = Path(directory)
                    copyfile(result["video"], scratch / "video.mp4")
                    srt = Path(result["subtitles"]).read_text(encoding="utf-8")
                    vtt = re.sub(
                        r"^\d+:\d{2}:\d{2},\d{3} --> \d+:\d{2}:\d{2},\d{3}$",
                        lambda match: match[0].replace(",", "."),
                        srt,
                        flags=re.MULTILINE,
                    )
                    (scratch / "subtitles.vtt").write_text(
                        f"WEBVTT\n\n{vtt}\n", encoding="utf-8"
                    )
                    (scratch / "subtitles.vtt").replace(public / "subtitles.vtt")
                    (scratch / "video.mp4").replace(public / "video.mp4")
                message = "已生成精简视频。"
                if result["status"] == "assembled_with_warnings":
                    message += "自动验收保留了质量提示，请查看成片。"
        except RuntimeError as exc:
            message = str(exc)
        except Exception:
            log.exception("Manim video generation failed for lecture %s", lecture_id)
            message = "视频生成失败，请查看服务日志。"
        finally:
            with self.lock:
                self._status_by_user.setdefault(cur_uid, {})[lecture_id] = message
                self._active_by_user[cur_uid] = None


class ManimVideoPlugin(Plugin):
    id = "manim-video"
    permissions = (
        PermissionSpec("manim_video.lecture.read", "查看讲解视频", Decision.ALLOW),
        PermissionSpec("manim_video.lecture.generate", "生成讲解视频", Decision.ALLOW),
    )
    requires = ("llm",)
    provides = ("manim-video",)

    def setup(self, ctx: PluginContext) -> None:
        llm = ctx.require("llm")
        llm.register_role(self.id, MANIM_ROLE, "Manim 视频")
        ctx.register_service(self.id, ManimVideoService(ctx.data_dir, llm))
