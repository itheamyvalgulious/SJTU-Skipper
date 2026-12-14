from __future__ import annotations

import math
import threading

from core.context import require_user_id, user_context
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import StepGroupSpec, StepSpec
from core.settings_spec import SettingsSpec, SettingType
from plugins.input.plugin import owned_upload
from plugins.input.sources import FFmpegSource, SourceSpec

from .recording import build_recording

_PREPARE_SETTINGS = [
    SettingsSpec(
        key="prepare.video_fps",
        label="视频帧率（帧/秒）",
        type=SettingType.FLOAT,
        default=4.0,
        group="媒体处理",
        scope="server",
    ),
    SettingsSpec(
        key="prepare.download_chunk_seconds",
        label="下载分片时长（秒）",
        type=SettingType.INT,
        default=120,
        group="媒体处理",
        scope="server",
    ),
]


def intervals(duration, seconds):
    return [
        (index * seconds, min(duration, (index + 1) * seconds))
        for index in range(math.ceil(duration / seconds))
    ]


class PreparePlugin(Plugin):
    id = "prepare"
    permissions = (
        PermissionSpec("prepare.source.add", "添加远程录像", Decision.ALLOW),
        PermissionSpec("prepare.run", "预处理课次", Decision.ALLOW),
    )
    requires = ("input", "settings")
    optional_requires = ("stt", "vlm", "notes")
    provides = ("prepare",)

    def setup(self, ctx: PluginContext):
        self.service = PrepareService(ctx)
        for spec in _PREPARE_SETTINGS:
            ctx.require("settings").register(spec)
        ctx.scheduler.register_pool(self.id, "download", "下载录像", default_limit=64)
        ctx.scheduler.register_pool(self.id, "ffmpeg", "媒体处理", default_limit=16)
        ctx.scheduler.register_phase_factory(
            "prepare",
            self.service._restore_phase,
            prepare=self.service._prepare_phase,
            on_initialized=self.service._initialized_phase,
        )
        ctx.register_service(self.id, self.service)

    def teardown(self):
        self.service.close()


class PrepareService:
    def __init__(self, ctx):
        self._ctx = ctx
        self._input = ctx.require("input")
        self._settings = ctx.require("settings")
        self._lock = threading.RLock()
        self._sources: list[FFmpegSource] = []
        self._closed = False

    def close(self):
        with self._lock:
            self._closed = True
            sources = tuple(self._sources)
        for source in sources:
            source.stop()

    def _prepare_phase(self, record, ctx):
        ctx.set_stage("resolve")
        record.meta = self._input.resolve_sources(dict(record.meta), ctx)
        meta = record.meta
        if ctx.is_cancelled():
            return
        if not meta.get("sources") or not all(meta["sources"]):
            raise ValueError("No media source is available")
        for source in meta["sources"]:
            if not source.startswith(("http://", "https://")):
                owned_upload(self._ctx.data_dir, record.user_id, source)
        if meta["mode"] != "live":
            ctx.set_stage("probe")
            self._recording_metadata(meta, ctx)
        if ctx.is_cancelled():
            return
        ctx.set_stage("materialize")
        self._input.save_metadata(meta, user_id=record.user_id)

    def _initialized_phase(self, record):
        if record.meta["auto_note"] and self._ctx.service("notes") is not None:
            with user_context(record.user_id):
                if not (
                    self._ctx.can("account.login") and self._ctx.can("notes.generate")
                ):
                    return
                self._ctx.require("notes").generate(record.class_id)

    def _restore_phase(self, record):
        stt = self._ctx.require("stt") if "stt" in record.meta["services"] else None
        vlm = self._ctx.require("vlm") if "vlm" in record.meta["services"] else None
        return (
            self._live_groups
            if record.meta["mode"] == "live"
            else self._recording_groups
        )({**record.meta, "user_id": record.user_id}, stt, vlm)

    def start_class(self, class_id: str, auto_note: bool = True):
        meta = self._input.get_class(class_id, resolve_media=False)
        meta["auto_note"] = auto_note
        return self._schedule(meta)

    def create_manual(
        self, title, source, kind="recording", auto_note=True, course_id: str = ""
    ):
        meta = self._input.create_manual(title, source, kind, course_id=course_id)
        meta["auto_note"] = auto_note
        return self._schedule(meta)

    def _schedule(self, meta):
        class_id = meta["class_id"]
        with self._lock:
            if self._closed:
                raise RuntimeError("Preparation service is closed")
        uid = require_user_id()
        db = self._ctx.service("central_db")
        if db is not None:
            scope_meta = {"title": meta.get("title", "")}
            if course_id := meta.get("course_id"):
                scope_meta["course_id"] = course_id
            db.register_scope(uid, "class", class_id, scope_meta)
        meta["services"] = [
            name
            for name in ("stt", "vlm")
            if (service := self._ctx.service(name)) is not None and service.enabled()
        ]
        can_note = self._ctx.service("notes") is not None and self._ctx.can(
            "notes.generate"
        )
        meta["auto_note"] = can_note and meta["auto_note"]
        meta["chunks_enabled"] = can_note and bool(
            self._settings.get("notes.chunks_enabled")
        )
        if "vlm" in meta["services"]:
            meta["vlm_window_seconds"] = max(
                1.0, float(self._settings.get("vlm.window_seconds"))
            )
            meta["vlm_chunk_seconds"] = float(self._settings.get("vlm.chunk_seconds"))
        if "stt" in meta["services"]:
            meta["stt_chunk_seconds"] = float(self._settings.get("stt.chunk_seconds"))
        meta["video_fps"] = float(self._settings.get("prepare.video_fps"))
        record = self._ctx.scheduler.create_phase(
            class_id, "prepare", user_id=uid, meta=meta, replace_completed=True
        )
        return {
            "ok": True,
            "class_id": class_id,
            "phase": record.model_dump(),
        }

    def _live_groups(self, meta, stt, vlm):
        def ingest(ctx):
            source = FFmpegSource(
                SourceSpec(meta["sources"][0]),
                ctx,
                audio=stt is not None,
                video=vlm is not None,
                audio_seconds=meta["stt_chunk_seconds"] if stt is not None else 0,
                video_seconds=meta["vlm_window_seconds"] if vlm is not None else 0,
                video_interval=meta["vlm_chunk_seconds"] if vlm is not None else None,
                fps=meta["video_fps"],
                max_frames=int(self._settings.get("vlm.max_frames"))
                if vlm is not None
                else 0,
                fusion=vlm is not None and bool(self._settings.get("vlm.fusion")),
            )
            with self._lock:
                if self._closed or ctx.is_cancelled():
                    return
                self._sources.append(source)
            try:
                source.run()
            finally:
                with self._lock:
                    self._sources.remove(source)

        steps = [
            StepSpec(
                "ingest",
                ingest,
                writes=("media/live.mkv",),
                quota_fn=lambda ctx: {"download": 1, "ffmpeg": 1},
            )
        ]
        if stt is not None:
            steps.append(
                StepSpec(
                    "stt",
                    stt.run_stt_live,
                    writes=("transcript.jsonl",),
                    quota_fn=lambda ctx: {"stt": 1},
                )
            )
        if vlm is not None:
            steps.append(
                StepSpec(
                    "live_vlm",
                    vlm.run_vlm_live,
                    writes=("visual.jsonl", "vlm/live_vlm"),
                    quota_fn=lambda ctx: {"llm": 1},
                )
            )
        notes = self._ctx.service("notes")
        if notes is not None and meta["chunks_enabled"]:
            steps.append(notes.live_step(meta, stt, vlm))
        return [StepGroupSpec("live_stream", tuple(steps))]

    def _recording_metadata(self, meta, ctx):
        self._input.probe(meta, ctx)
        if ctx.is_cancelled():
            return
        position = meta["duration"]
        chunks = [("download", "prepare.download_chunk_seconds")]
        chunks.extend(
            (name, f"{name}.chunk_seconds") for name in meta.get("services", [])
        )
        if meta.get("chunks_enabled"):
            chunks.append(("note", "notes.chunk_seconds"))
        for kind, key in chunks:
            seconds = float(self._settings.get(key))
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"{key} must be positive")
            meta[f"{kind}_intervals"] = intervals(position, seconds)
        if meta.get("chunks_enabled"):
            overlap = float(self._settings.get("notes.overlap_seconds"))
            if not math.isfinite(overlap) or overlap < 0:
                raise ValueError("notes.overlap_seconds must not be negative")
            meta["note_intervals"] = [
                {"start": start, "end": end, "context_start": max(0, start - overlap)}
                for start, end in meta["note_intervals"]
            ]

    def _download_lanes(self, estimate):
        pools = {pool["id"]: pool["limit"] for pool in self._ctx.scheduler.list_pools()}
        return max(
            1,
            min(pools["download"], math.ceil(estimate / 32_000_000)),
        )

    def _recording_groups(self, meta, stt, vlm):
        return build_recording(
            self._ctx, self._input, meta, stt, vlm, self._download_lanes
        )
