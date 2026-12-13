from __future__ import annotations

import json
import math
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from core.class_material import read_log
from core.context import (
    require_user_id,
    user_classes_dir,
    user_context,
    user_courses_dir,
    user_root_dir,
)
from core.lecture import source_id
from core.media import SourceKind
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    FileSpec,
    StepGroupSpec,
    StepSpec,
)
from core.services import ServiceRegistry
from core.settings_spec import SettingsSpec, SettingType
from integrations.sjtu_canvas import InputError

from .catalog import Catalog
from .download import MediaDownloader
from .sources import FFmpegSource, SourceSpec
from .tree import build_tree


class StreamView(StrEnum):
    MAIN = "main"
    SCREEN = "screen"


def intervals(duration, seconds):
    return [
        (index * seconds, min(duration, (index + 1) * seconds))
        for index in range(math.ceil(duration / seconds))
    ]


def overlaps(left, right):
    return left[0] < right[1] and right[0] < left[1]


@dataclass
class _UserInputState:
    catalog: Catalog
    lock: threading.RLock = field(default_factory=threading.RLock)
    directory_lock: threading.Lock = field(default_factory=threading.Lock)
    course_locks: dict[str, threading.Lock] = field(default_factory=dict)
    courses: dict[str, dict[str, Any]] = field(default_factory=dict)
    tree: list[dict[str, Any]] = field(default_factory=list)
    tree_loaded: bool = False
    tree_errors: list[str] = field(default_factory=list)
    classes: dict[str, dict[str, Any]] = field(default_factory=dict)


class InputService:
    def __init__(self, plugin: InputPlugin) -> None:
        self._plugin = plugin

    def get_tree(self):
        return self._plugin.get_tree()

    def get_classes(self):
        return self._plugin.get_classes()

    def refresh_tree(self):
        return self._plugin.refresh_tree()

    def get_course_classes(self, course_id):
        return self._plugin.get_course_classes(course_id)

    def start_class(self, class_id: str, auto_note: bool = True):
        return self._plugin.start_class(class_id, auto_note)

    def create_manual(
        self,
        title,
        source,
        kind="recording",
        auto_note=True,
        course_id: str = "",
    ):
        return self._plugin.create_manual(
            title, source, kind, auto_note, course_id=course_id
        )

    def get_class(self, class_id, resolve_media=True):
        return self._plugin.get_class(class_id, resolve_media=resolve_media)

    def delete_course(self, course_id: str):
        return self._plugin.delete_course(course_id)


class InputPlugin(Plugin):
    id = "input"
    requires = ("settings",)
    optional_requires = ("stt", "vlm", "notes", "telemetry")
    provides = ("input",)

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._user_states: dict[str, _UserInputState] = {}
        self._catalog_override: Any = None

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        self._lock = threading.RLock()
        self._user_states: dict[str, _UserInputState] = {}
        self._sources: list[FFmpegSource] = []
        self._closed = False
        for spec in _INPUT_SETTINGS:
            self._settings.register(spec)
        ctx.scheduler.register_pool(self.id, "download", "下载录像", default_limit=64)
        ctx.scheduler.register_pool(self.id, "ffmpeg", "媒体处理", default_limit=16)
        ctx.scheduler.register_phase_factory(
            "prepare",
            self._restore_phase,
            prepare=self._prepare_phase,
            on_initialized=self._initialized_phase,
        )
        ctx.events.on("settings.changed", self._settings_changed)
        ctx.register_service("input", InputService(self))

    def _resolve_user_token(self, uid: str) -> str:
        auth = ServiceRegistry.get(self._ctx.services, "auth")
        if auth is not None:
            try:
                decrypted = auth.get_decrypted_canvas_token(uid)
                if decrypted:
                    return decrypted
            except Exception:
                self._ctx.logger.debug(
                    "Could not read central encrypted token for %s", uid, exc_info=True
                )
        with user_context(uid):
            return str(self._settings.get("input.canvas_token") or "")

    def _register_scope(
        self,
        uid: str,
        scope_kind: str,
        scope_id: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        if not scope_id:
            return
        db = ServiceRegistry.get(self._ctx.services, "central_db")
        if db is not None:
            try:
                db.register_scope(uid, scope_kind, scope_id, meta)
            except Exception:
                self._ctx.logger.debug(
                    "Scope registration skipped for %s/%s:%s",
                    uid,
                    scope_kind,
                    scope_id,
                    exc_info=True,
                )

    def _state(self, user_id: str | None = None) -> _UserInputState:
        uid = user_id or require_user_id()
        with self._lock:
            state = self._user_states.get(uid)
            if state is None:
                catalog = self._catalog_override or Catalog(
                    settings=self._settings,
                    token_getter=lambda target_uid=uid: self._resolve_user_token(
                        target_uid
                    ),
                )
                state = _UserInputState(catalog=catalog)
                self._user_states[uid] = state
            return state

    @property
    def _catalog(self) -> Catalog:
        override = getattr(self, "_catalog_override", None)
        if override is not None:
            return override
        return self._state().catalog

    @_catalog.setter
    def _catalog(self, value: Any) -> None:
        self._catalog_override = value

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            sources = tuple(self._sources)
            states = list(self._user_states.values())
            self._user_states.clear()
        for source in sources:
            source.stop()
        for st in states:
            st.catalog.close()

    def _settings_changed(self, event):
        if event.get("key") in {"input.canvas_token", "input.canvas_base_url"}:
            uid = event.get("user_id") or require_user_id()
            st = self._state(uid)
            with st.directory_lock:
                st.catalog.reset()
                with st.lock:
                    st.tree_loaded = False
                    st.tree = [{**node, "loaded": False} for node in st.tree]

    def _prepare_phase(self, record, ctx):
        ctx.set_stage("resolve")
        meta = record.meta
        cid = record.class_id or record.scope.id
        if (
            not meta.get("sources")
            and not meta.get("videos")
            and not meta.get("live_id")
        ):
            meta = {**self._class_metadata(cid), **meta}
            record.meta = meta
        resolved = self._resolve_media(dict(meta), ctx)
        meta.update(resolved)
        if ctx.is_cancelled():
            return
        if not meta.get("sources") or not all(meta["sources"]):
            raise ValueError("No media source is available")
        if meta["mode"] != "live":
            ctx.set_stage("probe")
            self._recording_metadata(meta, ctx)
        if ctx.is_cancelled():
            return
        ctx.set_stage("materialize")
        root = self._ctx.class_dir(cid, user_id=record.user_id)
        (root / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def _initialized_phase(self, record):
        cid = record.class_id or record.scope.id
        if (
            record.meta.get("auto_note", True)
            and self._ctx.service("notes") is not None
        ):
            with user_context(record.user_id):
                self._ctx.require("notes").generate(cid)

    def _restore_phase(self, record):
        stt = self._ctx.require("stt") if "stt" in record.meta["services"] else None
        vlm = self._ctx.require("vlm") if "vlm" in record.meta["services"] else None
        return (
            self._live_groups
            if record.meta["mode"] == "live"
            else self._recording_groups
        )(record.meta, stt, vlm)

    def _default_course_info(self, uid: str) -> tuple[str, str] | None:
        db = ServiceRegistry.get(self._ctx.services, "central_db")
        if db is None:
            return None
        user = db.get_user(uid)
        if not user or user.get("auth_mode") != "email":
            return None
        name = str(
            user.get("display_name") or user.get("login_id") or uid
        ).strip()
        return f"default-{uid}", f"用户{name}的课程"

    def _default_course_state_path(self, uid: str) -> Path:
        return user_root_dir(self._ctx.data_dir, uid) / "default_course.json"

    def _is_default_course_deleted(self, uid: str) -> bool:
        path = self._default_course_state_path(uid)
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return False
        return bool(isinstance(data, dict) and data.get("deleted"))

    def _set_default_course_deleted(self, uid: str, deleted: bool) -> None:
        path = self._default_course_state_path(uid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"deleted": bool(deleted)}, ensure_ascii=False),
            encoding="utf-8",
        )

    def _build_default_course_node(self, uid: str) -> dict[str, Any] | None:
        info = self._default_course_info(uid)
        if info is None or self._is_default_course_deleted(uid):
            return None
        course_id, label = info
        self._register_scope(
            uid, "course", course_id, {"name": label, "is_default": True}
        )
        children = [
            {
                "id": item["class_id"],
                "label": item["title"] or item["class_id"],
                "subtitle": "",
                "live": False,
                "action": {
                    "action": "input.open_class",
                    "value": {
                        "id": item["class_id"],
                        "kind": "recording",
                        "course": course_id,
                        "name": item["title"] or item["class_id"],
                        "label": item["title"] or item["class_id"],
                        "videos": [],
                        "live_id": None,
                    },
                },
            }
            for item in self.get_classes()
            if item.get("course_id") == course_id
        ]
        return {
            "id": f"course:{course_id}",
            "course_id": course_id,
            "loaded": True,
            "label": label,
            "deletable": True,
            "children": children,
        }

    def get_tree(self):
        self._load_directory()
        return self._tree_response()

    def _tree_response(self, nodes=None, errors=None):
        uid = require_user_id()
        st = self._state(uid)
        with st.lock:
            tree = list(st.tree) if nodes is None else nodes
            errors = list(st.tree_errors) if errors is None else errors
        if nodes is None:
            default_node = self._build_default_course_node(uid)
            if default_node is not None and not any(
                item.get("course_id") == default_node["course_id"] for item in tree
            ):
                tree.append(default_node)
        return {"tree": tree, "classes": self.get_classes(), "errors": errors}

    def get_classes(self):
        uid = require_user_id()
        st = self._state(uid)
        with st.lock:
            classes = dict(st.classes)
        classes_root = user_classes_dir(self._ctx.data_dir, uid)
        if classes_root.is_dir():
            for path in sorted(classes_root.glob("*/meta.json")):
                try:
                    item = json.loads(path.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(item, dict) and item.get("class_id"):
                    classes[item["class_id"]] = item
        return [
            {
                "class_id": class_id,
                "title": item.get("title", ""),
                "course_id": str(item.get("course_id") or ""),
            }
            for class_id, item in classes.items()
        ]

    def refresh_tree(self):
        self._load_directory(refresh=True)
        return self._tree_response()

    def _load_directory(self, *, refresh=False):
        uid = require_user_id()
        st = self._state(uid)
        with st.directory_lock:
            with st.lock:
                if st.tree_loaded and not refresh:
                    return
                previous = {node["course_id"]: node for node in st.tree}
                st.tree = [{**node, "loaded": False} for node in st.tree]
            st.catalog.reset()
            try:
                courses = (
                    st.catalog.list_courses() if st.catalog.has_token() else []
                )
            except InputError as exc:
                with st.lock:
                    st.tree_loaded = True
                    st.tree_errors = [str(exc)]
                return
            nodes = build_tree(courses, {})
            for course, node in zip(courses, nodes):
                course_id = str(course["id"])
                node.update(course_id=course_id, loaded=False)
                self._register_scope(
                    uid, "course", course_id, {"name": course.get("name", "")}
                )
                if course_id in previous:
                    node["children"] = previous[course_id]["children"]
                    node["live"] = previous[course_id].get("live", False)
            with st.lock:
                st.courses = {str(course["id"]): course for course in courses}
                st.tree = nodes
                st.tree_loaded = True
                st.tree_errors = []

    def get_course_classes(self, course_id):
        uid = require_user_id()
        st = self._state(uid)
        course_id = str(course_id)
        self._load_directory()
        with st.lock:
            if course_id not in st.courses:
                default_node = self._build_default_course_node(uid)
                if default_node is not None and default_node["course_id"] == course_id:
                    return self._tree_response([default_node], [])
                # Allow saved/manual courses that have local class records for this user
                local_classes = [
                    c for c in self.get_classes() if c.get("course_id") == course_id
                ]
                if not local_classes:
                    raise KeyError("Course not found")
                synthetic_children = [
                    {
                        "id": c["class_id"],
                        "label": c["title"] or c["class_id"],
                        "subtitle": "",
                        "live": False,
                        "action": {
                            "action": "input.open_class",
                            "value": {
                                "id": c["class_id"],
                                "kind": "recording",
                                "course": course_id,
                                "name": c["title"] or c["class_id"],
                                "label": c["title"] or c["class_id"],
                                "videos": [],
                                "live_id": None,
                            },
                        },
                    }
                    for c in local_classes
                ]
                return self._tree_response(
                    [
                        {
                            "id": f"course:{course_id}",
                            "course_id": course_id,
                            "loaded": True,
                            "label": f"课程 {course_id}",
                            "children": synthetic_children,
                        }
                    ],
                    [],
                )
            course_lock = st.course_locks.get(course_id)
            if course_lock is None:
                course_lock = threading.Lock()
                st.course_locks[course_id] = course_lock
        with course_lock:
            with st.lock:
                node = next(
                    (n for n in st.tree if n["course_id"] == course_id), None
                )
                if node is None:
                    raise KeyError("Course not found")
                courses = list(st.courses.values())
            if node["loaded"]:
                return self._tree_response([node], [])
            try:
                recordings = st.catalog.list_recordings(course_id)
                date = datetime.now()
                lives = st.catalog.list_lives(
                    (date - timedelta(days=1)).strftime("%Y-%m-%d"),
                    (date + timedelta(days=1)).strftime("%Y-%m-%d"),
                )
            except InputError as exc:
                return self._tree_response([node], [str(exc)])
            loaded = next(
                n
                for n in build_tree(courses, {course_id: recordings}, lives)
                if n["id"] == node["id"]
            )
            loaded.update(course_id=course_id, loaded=True)
            classes = {}
            for child in loaded["children"]:
                value = dict(child["action"]["value"])
                value.update(
                    class_id=child["id"],
                    title=f"{value.get('name', '')} {value.get('label', '')}".strip(),
                    course_id=str(value.get("course") or ""),
                    source_kind=value["kind"],
                )
                classes[child["id"]] = value
                self._register_scope(
                    uid,
                    "class",
                    child["id"],
                    {"course_id": course_id, "title": value["title"]},
                )
            with st.lock:
                for index, current in enumerate(st.tree):
                    if current is node:
                        st.tree[index] = loaded
                        st.classes.update(classes)
                        return self._tree_response([loaded], [])
                    if current["course_id"] == course_id:
                        return self._tree_response([current], [])
            raise KeyError("Course not found")

    def _class_metadata(self, class_id, *, load=True):
        uid = require_user_id()
        st = self._state(uid)
        with st.lock:
            meta = st.classes.get(class_id)
        path = user_classes_dir(self._ctx.data_dir, uid) / class_id / "meta.json"
        if path.is_file():
            meta = json.loads(path.read_text("utf-8"))
        if meta is None and load:
            self._load_directory()
            course_id = class_id.rsplit("-", 2)[0]
            with st.lock:
                known_course = course_id in st.courses
            if known_course:
                result = self.get_course_classes(course_id)
                if result["errors"]:
                    raise InputError(result["errors"][0])
            with st.lock:
                meta = st.classes.get(class_id)
        if meta is None and not load:
            return {"class_id": class_id}
        if meta is None:
            raise KeyError("Class not found")
        meta = dict(meta)
        meta.pop("course_name", None)
        return meta

    def get_class(self, class_id, *, resolve_media=True):
        meta = self._class_metadata(class_id, load=resolve_media)
        return self._resolve_media(meta) if resolve_media else meta

    def _resolve_media(self, meta, ctx=None):
        st = self._state()
        class_id = meta["class_id"]
        live = meta.get("kind", meta.get("source_kind")) == SourceKind.LIVE
        meta.setdefault("sources", [])
        if ctx is not None and ctx.is_cancelled():
            return meta
        stream_parts = []
        streams = {}
        if live and meta.get("live_id"):
            devices = st.catalog.get_live_devices(str(meta["live_id"]))
            urls = [str(device["url"]) for device in devices if device.get("url")]
            if urls:
                index = int(self._settings.get("input.live_device"))
                streams["main"] = urls[min(index, len(urls) - 1)]
                if len(urls) > 1:
                    streams["screen"] = urls[1]
                meta["sources"] = [streams["main"]]
                stream_parts = [dict(streams)]
        elif meta.get("videos"):
            resolved = []
            for index, video in enumerate(meta["videos"]):
                if ctx is not None:
                    if ctx.is_cancelled():
                        return meta
                    ctx.report_progress(index, len(meta["videos"]), "sources")
                resolved.append(
                    st.catalog.get_recording_streams(
                        str(meta["course_id"]), str(video)
                    )
                )
            if ctx is not None:
                ctx.report_progress(len(resolved), len(resolved), "sources")
            meta["sources"] = [
                item.get("1") or next(iter(item.values()), "") for item in resolved
            ]
            stream_parts = [
                {
                    "main": item.get("1") or next(iter(item.values()), ""),
                    **({"screen": item["2"]} if item.get("2") else {}),
                }
                for item in resolved
            ]
        elif meta.get("sources"):
            for index, source in enumerate(meta["sources"]):
                main = (
                    source
                    if source.startswith(("http://", "https://"))
                    else f"/api/input/classes/{class_id}/media?part={index}"
                )
                stream_parts.append({"main": main})
        meta["mode"] = "live" if live else "recording"
        meta["stream_parts"] = stream_parts
        return meta

    def start_class(self, class_id: str, auto_note: bool = True):
        uid = require_user_id()
        meta = self._class_metadata(class_id, load=False)
        meta["auto_note"] = auto_note
        self._register_scope(
            uid, "class", class_id, {"title": meta.get("title", "")}
        )
        if meta.get("course_id"):
            self._register_scope(uid, "course", str(meta["course_id"]))
        return self._schedule(meta)

    def create_manual(
        self,
        title,
        source,
        kind="recording",
        auto_note=True,
        *,
        course_id: str = "",
    ):
        uid = require_user_id()
        st = self._state(uid)
        kind = SourceKind(kind)
        class_id = source_id(source)
        default_info = self._default_course_info(uid)
        effective_course_id = str(course_id or "").strip()
        if not effective_course_id and default_info is not None:
            effective_course_id = default_info[0]
        meta: dict[str, Any] = {
            "class_id": class_id,
            "title": title,
            "source_kind": kind,
            "sources": [source],
            "mode": "live" if kind == SourceKind.LIVE else "recording",
            "auto_note": auto_note,
        }
        if effective_course_id:
            meta["course_id"] = effective_course_id
            scope_meta: dict[str, Any] = {}
            if default_info is not None and effective_course_id == default_info[0]:
                self._set_default_course_deleted(uid, False)
                scope_meta = {"name": default_info[1], "is_default": True}
            self._register_scope(uid, "course", effective_course_id, scope_meta)
        self._register_scope(uid, "class", class_id, {"title": title})
        with st.lock:
            st.classes[class_id] = meta
        return self._schedule(meta)

    def delete_course(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        cid_str = str(course_id).strip()
        default_info = self._default_course_info(uid)
        if default_info is None or cid_str != default_info[0]:
            raise PermissionError("仅允许删除默认课程。")

        st = self._state(uid)
        db = ServiceRegistry.get(self._ctx.services, "central_db")
        uploads_root = (user_root_dir(self._ctx.data_dir, uid) / "uploads").resolve()
        target_classes = [
            item["class_id"]
            for item in self.get_classes()
            if item.get("course_id") == cid_str
        ]
        try:
            snap = self._ctx.scheduler.snapshot(user_id=uid)
            phases = list(getattr(snap, "phases", []))
        except Exception:
            phases = []

        target_set = set(target_classes)
        for phase in phases:
            p_class = getattr(phase, "class_id", None)
            p_course = getattr(phase, "course_id", None)
            p_scope = getattr(phase, "scope", None)
            p_state = str(getattr(phase, "state", ""))
            if p_state == "completed":
                continue
            try:
                if p_class in target_set:
                    self._ctx.scheduler.cancel_phase(
                        p_class, phase.phase, user_id=uid, scope_kind="class"
                    )
                elif p_scope and p_scope.kind == "course" and p_scope.id == cid_str:
                    self._ctx.scheduler.cancel_phase(
                        cid_str, phase.phase, user_id=uid, scope_kind="course"
                    )
                elif p_course == cid_str and p_class:
                    self._ctx.scheduler.cancel_phase(
                        p_class, phase.phase, user_id=uid, scope_kind="class"
                    )
            except Exception:
                self._ctx.logger.debug(
                    "Failed cancelling phase during default course deletion",
                    exc_info=True,
                )

        classes_root = user_classes_dir(self._ctx.data_dir, uid)
        for class_id in target_classes:
            meta_path = classes_root / class_id / "meta.json"
            if meta_path.is_file():
                try:
                    meta = json.loads(meta_path.read_text("utf-8"))
                    for src in meta.get("sources", []):
                        src_str = str(src)
                        if not src_str.startswith(("http://", "https://")):
                            src_path = Path(src_str).expanduser().resolve()
                            if (
                                str(src_path).startswith(str(uploads_root) + "/")
                                and src_path.is_file()
                            ):
                                src_path.unlink(missing_ok=True)
                except Exception:
                    self._ctx.logger.debug(
                        "Failed cleaning uploaded media for %s", class_id, exc_info=True
                    )
            shutil.rmtree(classes_root / class_id, ignore_errors=True)
            with st.lock:
                st.classes.pop(class_id, None)
            if db is not None:
                db.delete_scope(uid, "class", class_id)

        shutil.rmtree(
            user_courses_dir(self._ctx.data_dir, uid) / cid_str, ignore_errors=True
        )
        if db is not None:
            db.delete_scope(uid, "course", cid_str)
        self._set_default_course_deleted(uid, True)
        with st.lock:
            st.tree = [
                node for node in st.tree if node.get("course_id") != cid_str
            ]
        return {
            "ok": True,
            "course_id": cid_str,
            "deleted_classes": target_classes,
        }

    def _schedule(self, meta):
        uid = require_user_id()
        class_id = meta["class_id"]
        with self._lock:
            if self._closed:
                raise RuntimeError("Input service is closed")
        meta["services"] = [
            name
            for name in ("stt", "vlm")
            if self._ctx.service(name) is not None and self._ctx.service(name).enabled()
        ]
        meta["chunks_enabled"] = (
            bool(meta.get("auto_note", True))
            and self._ctx.service("notes") is not None
            and bool(self._settings.get("notes.chunks_enabled"))
        )
        if "vlm" in meta["services"]:
            meta["vlm_window_seconds"] = max(
                1.0, float(self._settings.get("vlm.window_seconds"))
            )
            meta["vlm_chunk_seconds"] = float(self._settings.get("vlm.chunk_seconds"))
        if "stt" in meta["services"]:
            meta["stt_chunk_seconds"] = float(self._settings.get("stt.chunk_seconds"))
        meta["video_fps"] = float(self._settings.get("input.video_fps"))
        record = self._ctx.scheduler.create_phase(
            class_id,
            "prepare",
            user_id=uid,
            meta=meta,
            replace_completed=True,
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
        if notes is not None and meta.get("chunks_enabled", True):
            steps.append(notes.live_step(meta, stt, vlm))
        return [StepGroupSpec("live_stream", tuple(steps))]

    def _recording_path(self, meta, index, url, *, user_id: str | None = None):
        uid = user_id or require_user_id()
        videos = meta.get("videos", [])
        identity = str(videos[index]) if index < len(videos) else url
        return (
            user_classes_dir(self._ctx.data_dir, uid)
            / meta["class_id"]
            / "phases"
            / "prepare"
            / "media"
            / f"{source_id(identity)}.bin"
        )

    def _recording_metadata(self, meta, ctx):
        parts, position = [], 0.0
        for index, url in enumerate(meta["sources"]):
            if ctx.is_cancelled():
                return
            ctx.report_progress(index, len(meta["sources"]), "sources")
            probe_url = url
            if url.startswith(("http://", "https://")):
                cached = self._recording_path(
                    meta, index, url, user_id=ctx.user_id
                )
                if cached.is_file():
                    probe_url = str(cached)
            result = ctx.run_process(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration,bit_rate",
                    "-of",
                    "json",
                    probe_url,
                ]
            )
            info = json.loads(result.stdout)["format"]
            duration = float(info["duration"])
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("The recording duration must be positive")
            parts.append(
                {
                    "url": url,
                    "index": index,
                    "start": position,
                    "end": position + duration,
                    "bit_rate": float(info.get("bit_rate") or 2_000_000),
                }
            )
            position += duration
        ctx.report_progress(len(parts), len(parts), "sources")
        meta["parts"], meta["duration"] = parts, position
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
        groups, downloads, recognition = [], [], []
        connections = next(
            pool["limit"]
            for pool in self._ctx.scheduler.list_pools()
            if pool["id"] == "download"
        )
        downloader = MediaDownloader(connections=connections)
        download_progress = {}
        progress_lock = threading.Lock()
        last_progress = 0.0
        remote_count = sum(
            part["url"].startswith(("http://", "https://")) for part in meta["parts"]
        )

        def report_download(uid, index, completed, total):
            nonlocal last_progress
            with progress_lock:
                download_progress[index] = (completed, total)
                terminal = len(download_progress) == remote_count and all(
                    total and completed >= total
                    for completed, total in download_progress.values()
                )
                now = time.monotonic()
                if now - last_progress < 0.5 and not terminal:
                    return
                last_progress = now
                progress = {
                    "completed": sum(value[0] for value in download_progress.values()),
                    "unit": "bytes",
                }
                if len(download_progress) == remote_count and all(
                    value[1] for value in download_progress.values()
                ):
                    progress["total"] = sum(
                        value[1] for value in download_progress.values()
                    )
                self._ctx.scheduler.report_phase_progress(
                    meta["class_id"],
                    "prepare",
                    "download",
                    progress,
                    user_id=uid,
                )

        @contextmanager
        def cache_resource(resources, part, uid):
            path = self._recording_path(meta, part["index"], part["url"], user_id=uid)
            handle = downloader.start(
                part["url"],
                path,
                stop_event=resources.cancel_event,
                on_progress=lambda completed, total: report_download(
                    uid, part["index"], completed, total
                ),
            )
            remove_cancel = resources.cancel_event.on_cancel(handle.close)
            try:
                yield handle
                handle.set_prefetch(True)
                result = handle.wait()
                if not result.ok:
                    raise OSError(result.error)
            finally:
                remove_cancel()
                handle.close()

        def cached_source(ctx, part):
            if not part["url"].startswith(("http://", "https://")):
                return part["url"]
            return ctx.resources.acquire(
                ("input.recording", part["index"]),
                lambda: cache_resource(ctx.resources, part, ctx.user_id),
            ).input_url

        for index, (start, end) in enumerate(meta["download_intervals"]):
            step_id = f"download_{index:04d}"
            sources = [
                part
                for part in meta["parts"]
                if overlaps((start, end), (part["start"], part["end"]))
            ]
            estimate = sum(
                (min(end, part["end"]) - max(start, part["start"]))
                * part["bit_rate"]
                / 8
                for part in sources
            )
            manifest_name = f"chunks/media_{index:04d}.json"
            media_names = tuple(
                f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
                for part_index in range(len(sources))
                for lane in range(connections)
            )

            def quota(ctx, estimate=estimate):
                lanes = self._download_lanes(estimate)
                return {"download": lanes}

            def download(
                ctx,
                sources=sources,
                start=start,
                end=end,
                index=index,
                manifest_name=manifest_name,
            ):
                lanes = ctx.quota["download"]
                jobs = []
                for part_index, part in enumerate(sources):
                    lo, hi = max(start, part["start"]), min(end, part["end"])
                    for lane in range(lanes):
                        a, b = (
                            lo + (hi - lo) * lane / lanes,
                            lo + (hi - lo) * (lane + 1) / lanes,
                        )
                        name = f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
                        jobs.append((part, a, b, name))

                def fetch(job):
                    part, a, b, name = job
                    target = ctx.workspace.path(name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    ctx.run_process(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-y",
                            "-copyts",
                            "-start_at_zero",
                            "-ss",
                            str(a - part["start"]),
                            "-i",
                            cached_source(ctx, part),
                            "-to",
                            str(b - part["start"]),
                            "-map",
                            "0:v:0?",
                            "-map",
                            "0:a:0?",
                            "-c",
                            "copy",
                            "-avoid_negative_ts",
                            "disabled",
                            str(target),
                        ]
                    )
                    return {
                        "path": name,
                        "start": a,
                        "end": b,
                        "media_start": a - part["start"],
                    }

                with ThreadPoolExecutor(max_workers=lanes) as pool:
                    parts = list(pool.map(fetch, jobs))
                ctx.workspace.path(manifest_name).write_text(
                    json.dumps({"parts": parts}), encoding="utf-8"
                )

            groups.append(
                StepGroupSpec(
                    step_id,
                    (
                        StepSpec(
                            step_id,
                            download,
                            writes=(manifest_name, *media_names),
                            quota_fn=quota,
                            meta={"start": start, "end": end},
                        ),
                    ),
                )
            )
            downloads.append((step_id, (start, end), manifest_name, media_names))

        stt_status_files: list[str] = []
        for kind, service in (("stt", stt), ("vlm", vlm)):
            if service is None or kind not in meta["services"]:
                continue
            for index, (start, end) in enumerate(meta[f"{kind}_intervals"]):
                step_id = f"{kind}_{index:04d}"
                media_end = (
                    min(end, start + meta["vlm_window_seconds"])
                    if kind == "vlm"
                    else end
                )
                inputs = [
                    item for item in downloads if overlaps((start, media_end), item[1])
                ]
                reads = tuple(
                    FileSpec(phase="prepare", path=name)
                    for item in inputs
                    for name in (item[2], *item[3])
                )
                runner = (
                    service.run_stt_chunk if kind == "stt" else service.run_vlm_chunk
                )
                dependencies = tuple(item[0] for item in inputs)
                audio_name = f"audio/{step_id}.pcm"

                def recognition_quota(ctx, kind=kind):
                    if kind == "stt":
                        checker = getattr(service, "quota_available", None)
                        if callable(checker) and not checker(ctx):
                            return {}
                        return {"stt": 1}
                    return {"llm": 1}

                if kind == "stt":
                    decode_id = f"audio_{index:04d}"

                    def decode_audio(
                        ctx, inputs=inputs, start=start, end=end, name=audio_name, service=service
                    ):
                        from .sources import read_audio

                        target = ctx.workspace.path(name)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        checker = getattr(service, "quota_available", None)
                        if callable(checker) and not checker(ctx):
                            target.write_bytes(b"")
                            ctx.report_progress(end - start, end - start, "seconds")
                            return
                        completed = 0.0
                        ctx.report_progress(0, end - start, "seconds")
                        with target.open("wb") as output:
                            for item in inputs:
                                parts = json.loads(
                                    ctx.workspace.path(item[2]).read_text("utf-8")
                                )["parts"]
                                for part in sorted(
                                    parts, key=lambda part: part["start"]
                                ):
                                    lo, hi = (
                                        max(start, part["start"]),
                                        min(end, part["end"]),
                                    )
                                    if hi <= lo or ctx.is_cancelled():
                                        continue
                                    for block in read_audio(
                                        str(ctx.workspace.path(part["path"])),
                                        part["media_start"] + lo - part["start"],
                                        hi - lo,
                                        ctx=ctx,
                                    ):
                                        output.write(block)
                                        completed += len(block) / 32000
                                        ctx.report_progress(
                                            completed, end - start, "seconds"
                                        )

                    groups.append(
                        StepGroupSpec(
                            decode_id,
                            (
                                StepSpec(
                                    decode_id,
                                    decode_audio,
                                    reads=reads,
                                    writes=(audio_name,),
                                    quota_fn=lambda ctx: {"ffmpeg": 1},
                                    meta={"start": start, "end": end},
                                ),
                            ),
                            depends_on=dependencies,
                        )
                    )
                    reads = (FileSpec(phase="prepare", path=audio_name),)
                    dependencies = (decode_id,)

                    def recognize(ctx, start=start, end=end, runner=runner):
                        runner(ctx, start, end)
                else:
                    decode_id = f"video_{index:04d}"
                    image_dir = f"vlm/{step_id}"

                    def prepare_video(
                        ctx,
                        inputs=inputs,
                        start=start,
                        window_end=media_end,
                        prepare=service.prepare_vlm_chunk,
                    ):
                        parts = []
                        for item in inputs:
                            for part in json.loads(
                                ctx.workspace.path(item[2]).read_text("utf-8")
                            )["parts"]:
                                parts.append(
                                    {
                                        **part,
                                        "path": str(ctx.workspace.path(part["path"])),
                                    }
                                )
                        ctx.workspace.path("media.json").write_text(
                            json.dumps({"parts": parts}),
                            encoding="utf-8",
                        )
                        prepare(ctx, start, window_end)

                    groups.append(
                        StepGroupSpec(
                            decode_id,
                            (
                                StepSpec(
                                    decode_id,
                                    prepare_video,
                                    reads=reads,
                                    writes=(image_dir,),
                                    quota_fn=lambda ctx: {"ffmpeg": 1},
                                    meta={"start": start, "end": end},
                                ),
                            ),
                            depends_on=dependencies,
                        )
                    )
                    reads = (FileSpec(phase="prepare", path=image_dir),)
                    dependencies = (decode_id,)

                    def recognize(ctx, start=start, end=media_end, runner=runner):
                        runner(ctx, start, end)

                if kind == "stt":
                    status_name = f"stt/{step_id}.status.json"
                    writes = (f"{kind}/{step_id}.jsonl", status_name)
                    stt_status_files.append(status_name)
                else:
                    writes = (f"{kind}/{step_id}.jsonl",)
                groups.append(
                    StepGroupSpec(
                        step_id,
                        (
                            StepSpec(
                                step_id,
                                recognize,
                                reads=reads,
                                writes=writes,
                                quota_fn=recognition_quota,
                                meta={"start": start, "end": end},
                            ),
                        ),
                        depends_on=dependencies,
                    )
                )
                recognition.append((step_id, (start, end), writes[0]))

        notes = self._ctx.service("notes")
        if notes is not None and meta.get("chunks_enabled", True):
            for index, interval in enumerate(meta["note_intervals"]):
                inputs = [
                    item
                    for item in recognition
                    if overlaps((interval["context_start"], interval["end"]), item[1])
                ]
                groups.append(
                    notes.chunk_group(
                        index,
                        interval["start"],
                        interval["end"],
                        interval["context_start"],
                        tuple(
                            FileSpec(phase="prepare", path=item[2]) for item in inputs
                        ),
                        tuple(item[0] for item in inputs),
                    )
                )

        def merge(ctx):
            counts: dict[str, int] = {}
            for kind, filename in (
                ("stt", "transcript.jsonl"),
                ("vlm", "visual.jsonl"),
            ):
                records = [
                    record
                    for item in recognition
                    if item[0].startswith(kind + "_")
                    for record in read_log(ctx.workspace.path(item[2]))
                ]
                records.sort(key=lambda item: float(item.get("start") or 0))
                if kind == "vlm" and vlm is not None:
                    records = vlm.merge_records(records)
                counts[kind] = len(records)
                with ctx.workspace.path(filename).open("w", encoding="utf-8") as handle:
                    for item in records:
                        handle.write(json.dumps(item, ensure_ascii=False) + "\n")

            degraded_reasons = []
            for sfile in stt_status_files:
                spath = ctx.workspace.path(sfile)
                if spath.is_file():
                    try:
                        sdata = json.loads(spath.read_text("utf-8"))
                        if sdata.get("degraded") and sdata.get("reason"):
                            degraded_reasons.append(str(sdata["reason"]))
                    except (OSError, ValueError):
                        continue
            stt_enabled = "stt" in meta.get("services", [])
            has_transcript = counts.get("stt", 0) > 0
            has_visual = counts.get("vlm", 0) > 0
            visual_only = not has_transcript and has_visual
            reason = (
                degraded_reasons[0]
                if degraded_reasons
                else ("stt_disabled" if not stt_enabled else ("no_speech" if visual_only else ""))
            )
            ctx.workspace.path("stream_status.json").write_text(
                json.dumps(
                    {
                        "has_transcript": has_transcript,
                        "has_visual": has_visual,
                        "visual_only": visual_only,
                        "stt_degraded": bool(degraded_reasons) or not stt_enabled,
                        "reason": reason,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self._ctx.events.emit("reader.updated", class_id=ctx.class_id)

        merge_reads = tuple(
            FileSpec(phase="prepare", path=item[2]) for item in recognition
        ) + tuple(
            FileSpec(phase="prepare", path=sname) for sname in stt_status_files
        )
        groups.append(
            StepGroupSpec(
                "merge",
                (
                    StepSpec(
                        "merge",
                        merge,
                        reads=merge_reads,
                        writes=(
                            "transcript.jsonl",
                            "visual.jsonl",
                            "stream_status.json",
                        ),
                    ),
                ),
                depends_on=tuple(item[0] for item in recognition)
                or tuple(item[0] for item in downloads),
            )
        )
        return sorted(
            groups,
            key=lambda group: max(
                (step.meta.get("end", math.inf) for step in group.steps),
                default=math.inf,
            ),
        )


_INPUT_SETTINGS = [
    SettingsSpec(
        key="prepare.download_chunk_seconds",
        label="下载分片时长（秒）",
        type=SettingType.INT,
        default=120,
        group="媒体处理",
    ),
    SettingsSpec(
        key="input.canvas_token",
        label="访问令牌",
        type=SettingType.STRING,
        default="",
        group="Canvas",
        env=("CANVAS_TOKEN",),
        order=10,
        secret=True,
    ),
    SettingsSpec(
        key="input.canvas_base_url",
        label="Canvas 地址",
        type=SettingType.STRING,
        default="https://oc.sjtu.edu.cn",
        group="Canvas",
        env=("CANVAS_BASE_URL",),
        order=0,
    ),
    SettingsSpec(
        key="input.video_fps",
        label="视频帧率（帧/秒）",
        type=SettingType.FLOAT,
        default=4.0,
        group="播放",
    ),
    SettingsSpec(
        key="input.live_device",
        label="默认设备索引",
        type=SettingType.SELECT,
        default="0",
        group="直播",
        options=("0", "1", "2", "3"),
    ),
]
