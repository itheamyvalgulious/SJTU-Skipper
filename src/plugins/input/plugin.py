from __future__ import annotations

import json
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from core.auth import SecretDecryptionError
from core.context import require_user_id, user_classes_dir, user_context
from core.lecture import source_id
from core.media import SourceKind
from core.plugin import Plugin, PluginContext
from core.settings_spec import SettingsSpec, SettingType
from integrations.sjtu_canvas import InputError

from .catalog import Catalog
from .tree import build_tree


class StreamView(StrEnum):
    MAIN = "main"
    SCREEN = "screen"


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

    def get_class(self, class_id, resolve_media=True):
        return self._plugin.get_class(class_id, resolve_media=resolve_media)

    def recording_path(self, class_id: str, video_number: int) -> Path:
        return self._plugin.recording_path(class_id, video_number)

    def resolve_sources(self, meta, ctx):
        return self._plugin.resolve_sources(meta, ctx)

    def save_metadata(self, meta, *, user_id: str):
        self._plugin.save_metadata(meta, user_id=user_id)

    def create_manual(self, title, source, kind, *, course_id: str = ""):
        return self._plugin.create_manual(title, source, kind, course_id=course_id)

    def probe(self, meta, ctx):
        self._plugin._recording_metadata(meta, ctx)

    def cache_path(self, meta, index, url, *, user_id: str | None = None):
        return self._plugin._recording_path(meta, index, url, user_id=user_id)


class InputPlugin(Plugin):
    id = "input"
    requires = ("settings",)
    provides = ("input",)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._user_states: dict[str, _UserInputState] = {}

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        for spec in _INPUT_SETTINGS:
            self._settings.register(spec)
        ctx.events.on("settings.changed", self._settings_changed)
        ctx.register_service("input", InputService(self))

    def _resolve_user_token(self, uid: str) -> str:
        auth = self._ctx.service("auth")
        if auth is None:
            return ""
        try:
            return auth.get_decrypted_canvas_token(uid)
        except SecretDecryptionError:
            self._ctx.logger.debug("Cannot read the Canvas token for %s", uid, exc_info=True)
            return ""

    def _register_scope(self, uid, kind, scope_id, meta):
        db = self._ctx.service("central_db")
        if db is not None:
            db.register_scope(uid, kind, scope_id, meta)

    def _state(self, user_id: str | None = None) -> _UserInputState:
        uid = user_id or require_user_id()
        with self._lock:
            state = self._user_states.get(uid)
            if state is None:
                catalog = Catalog(
                    settings=self._settings,
                    token_getter=lambda: self._resolve_user_token(uid),
                )
                state = _UserInputState(catalog=catalog)
                self._user_states[uid] = state
            return state

    def teardown(self) -> None:
        with self._lock:
            states, self._user_states = self._user_states, {}
        for state in states.values():
            state.catalog.close()

    def _settings_changed(self, event):
        if event.get("key") in {"input.canvas_token", "input.canvas_base_url"}:
            uid = event.get("user_id") or require_user_id()
            st = self._state(uid)
            with st.directory_lock:
                st.catalog.reset()
                with st.lock:
                    st.tree_loaded = False
                    st.tree = [{**node, "loaded": False} for node in st.tree]

    def resolve_sources(self, meta, ctx):
        with user_context(ctx.user_id):
            if not (meta.get("sources") or meta.get("videos") or meta.get("live_id")):
                meta = {**self._class_metadata(meta["class_id"]), **meta}
            return self._resolve_media(meta, ctx)

    def save_metadata(self, meta, *, user_id: str):
        root = self._ctx.class_dir(meta["class_id"], user_id=user_id)
        (root / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def get_tree(self):
        self._load_directory()
        return self._tree_response()

    def _tree_response(self, nodes=None, errors=None):
        st = self._state()
        with st.lock:
            tree = list(st.tree) if nodes is None else nodes
            errors = list(st.tree_errors) if errors is None else errors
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
        class_id = meta["class_id"]
        live = meta.get("kind", meta.get("source_kind")) == SourceKind.LIVE
        meta.setdefault("sources", [])
        if ctx is not None and ctx.is_cancelled():
            return meta
        stream_parts = []
        if live and meta.get("live_id"):
            devices = self._state().catalog.get_live_devices(str(meta["live_id"]))
            urls = [str(device["url"]) for device in devices if device.get("url")]
            if urls:
                index = int(self._settings.get("input.live_device"))
                streams = {"main": urls[min(index, len(urls) - 1)]}
                if len(urls) > 1:
                    streams["screen"] = urls[1]
                meta["sources"] = [streams["main"]]
                stream_parts = [streams]
        elif meta.get("videos"):
            catalog = self._state().catalog
            resolved = []
            for index, video in enumerate(meta["videos"]):
                if ctx is not None:
                    if ctx.is_cancelled():
                        return meta
                    ctx.report_progress(index, len(meta["videos"]), "sources")
                resolved.append(
                    catalog.get_recording_streams(
                        str(meta["course_id"]), str(video)
                    )
                )
            if ctx is not None:
                ctx.report_progress(len(resolved), len(resolved), "sources")
            stream_parts = [
                {
                    "main": item.get("1") or next(iter(item.values()), ""),
                    **({"screen": item["2"]} if item.get("2") else {}),
                }
                for item in resolved
            ]
            meta["sources"] = [part["main"] for part in stream_parts]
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

    def create_manual(self, title, source, kind="recording", *, course_id: str = ""):
        kind = SourceKind(kind)
        class_id = source_id(source)
        meta = {
            "class_id": class_id,
            "title": title,
            "source_kind": kind,
            "sources": [source],
            "mode": "live" if kind == SourceKind.LIVE else "recording",
        }
        if course_id:
            meta["course_id"] = str(course_id)
        state = self._state()
        with state.lock:
            state.classes[class_id] = meta
        return dict(meta)

    def recording_path(self, class_id: str, video_number: int) -> Path:
        """Return a local main recording without resolving or downloading media."""
        if type(video_number) is not int or video_number < 1:
            raise ValueError("Invalid video number")
        meta = self.get_class(class_id, resolve_media=False)
        if meta.get("mode") == "live":
            if video_number != 1:
                raise ValueError("Live classes have only one recording")
            path = (
                user_classes_dir(self._ctx.data_dir)
                / class_id
                / "phases/prepare/media/live.mkv"
            )
        else:
            index = video_number - 1
            sources = meta.get("sources", [])
            if index >= len(sources) or not sources[index]:
                raise ValueError("No such recording")
            source = sources[index]
            path = (
                self._recording_path(meta, index, source)
                if source.startswith(("http://", "https://"))
                else Path(source)
            )
        if not path.is_file() or path.suffix == ".part":
            raise FileNotFoundError("Recording unavailable")
        return path

    def _recording_path(self, meta, index, url, *, user_id: str | None = None):
        videos = meta.get("videos", [])
        identity = str(videos[index]) if index < len(videos) else url
        return (
            user_classes_dir(self._ctx.data_dir, user_id)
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
                cached = self._recording_path(meta, index, url, user_id=ctx.user_id)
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


_INPUT_SETTINGS = [
    SettingsSpec(
        key="input.canvas_token",
        label="访问令牌",
        type=SettingType.STRING,
        default="",
        group="Canvas",
        env=("CANVAS_TOKEN",),
        secret=True,
        order=10,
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
        key="input.live_device",
        label="默认设备索引",
        type=SettingType.SELECT,
        default="0",
        group="直播",
        options=("0", "1", "2", "3"),
    ),
]
