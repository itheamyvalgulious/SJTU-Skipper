"""The Manim service for published class notes."""

from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Condition, Thread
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
        self.lock = Condition()
        self._requests: dict[str, str] = {}
        self._closed = False
        self._active_by_user = {}
        self._started_by_user = {}
        self._status_by_user = {}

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
            raise ValueError("讲义编号无效。")
        class_id = match[1]
        folder = base / "classes" / class_id
        notes = folder / "phases/note/note_knowledge.md"
        output = folder / "phases/manim"
        run_dir = base / "manim-runs" / "classes" / class_id / "concise"
        if any(path.resolve() != path for path in (notes, output, run_dir)):
            raise ValueError("讲义路径无效。")
        if not notes.is_file() or not notes.stat().st_size:
            raise KeyError("该课次还没有发布知识讲义。")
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
                        "status": statuses.get(lecture_id, ""),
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
        return {
            "lectures": [item[1] for item in entries],
            "active": active,
            "elapsed_seconds": elapsed,
        }

    def media(self, lecture_id, name):
        if name not in _MEDIA:
            raise KeyError("媒体文件不存在。")
        root = self.lecture(lecture_id).output
        path = root / name
        if not path.is_file(follow_symlinks=False):
            raise KeyError("媒体文件不存在。")
        return path

    @contextmanager
    def _request(self, request_id):
        with self.lock:
            if self._closed:
                raise RuntimeError("The Manim service is closed")
            self._requests[request_id] = require_user_id()
        try:
            yield
        finally:
            with self.lock:
                del self._requests[request_id]

    def close(self):
        with self.lock:
            self._closed = True
            requests = tuple(self._requests.items())
        for request_id, uid in requests:
            try:
                with user_context(uid):
                    self.llm.cancel(request_id)
            except Exception:
                log.exception("Cannot cancel Manim request %s", request_id)
        with self.lock:
            self.lock.wait_for(lambda: not self._active_by_user)

    def _finish(self, uid, lecture_id, message):
        with self.lock:
            self._status_by_user.setdefault(uid, {})[lecture_id] = message
            self._active_by_user.pop(uid, None)
            self._started_by_user.pop(uid, None)
            self.lock.notify_all()

    def start(self, lecture_id):
        cur_uid = require_user_id()
        lecture = self.lecture(lecture_id, uid=cur_uid)
        with self.lock:
            if self._closed:
                raise RuntimeError("The Manim service is closed")
            if self._active_by_user.get(cur_uid) is not None:
                raise RuntimeError("已有 Manim 任务正在生成。")
            self._active_by_user[cur_uid] = lecture.id
            self._started_by_user[cur_uid] = monotonic()
            self._status_by_user.setdefault(cur_uid, {})[lecture.id] = (
                "正在检查模型和渲染环境"
            )
        try:
            Thread(
                target=self.generate,
                args=(lecture, cur_uid),
                name="manim-video",
                daemon=True,
            ).start()
        except BaseException:
            self._finish(cur_uid, lecture_id, "无法启动视频生成任务．请重试．")
            raise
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
                if self._closed:
                    return
                source = lecture.notes.stat()
                settings, transport = configured_model(
                    self.llm, request_scope=self._request
                )
                with observe_stages(
                    lambda stage: self.update_stage(cur_uid, lecture_id, stage)
                ):
                    result = generate_concise(
                        lecture.notes,
                        lecture.run_dir,
                        settings=replace(settings, workers="all"),
                        transport=transport,
                    )
            if self._closed:
                return
            if result["status"] == "failed":
                message = result["error"]
            else:
                self.update_stage(cur_uid, lecture_id, "发布成片与字幕")
                public = self.lecture(lecture_id, uid=cur_uid).output
                public.mkdir(exist_ok=True)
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
                    live = lecture.notes.stat()
                    if (
                        source.st_ino != live.st_ino
                        or source.st_mtime_ns != live.st_mtime_ns
                    ):
                        raise RuntimeError("完整笔记已变更．请重新生成视频．")
                    if self._closed:
                        return
                    subtitles = public / "subtitles.vtt"
                    backup = scratch / "previous.vtt"
                    if subtitles.is_file(follow_symlinks=False):
                        backup.hardlink_to(subtitles)
                    (scratch / "subtitles.vtt").replace(subtitles)
                    try:
                        (scratch / "video.mp4").replace(public / "video.mp4")
                    except OSError:
                        if backup.exists():
                            backup.replace(subtitles)
                        else:
                            subtitles.unlink(missing_ok=True)
                        raise
                message = "已生成精简视频。"
                if result["status"] == "assembled_with_warnings":
                    message += "自动验收保留了质量提示，请查看成片。"
        except RuntimeError as exc:
            message = str(exc)
        except Exception:
            log.exception("Manim video generation failed for lecture %s", lecture_id)
            message = "视频生成失败，请查看服务日志。"
        finally:
            self._finish(cur_uid, lecture_id, message)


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
        self.service = ManimVideoService(ctx.data_dir, llm)
        ctx.register_service(self.id, self.service)

    def teardown(self) -> None:
        self.service.close()
