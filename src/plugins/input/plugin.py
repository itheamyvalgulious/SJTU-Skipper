from __future__ import annotations

import json
import math
import threading
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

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

    def save_metadata(self, meta):
        self._plugin.save_metadata(meta)

    def create_manual(self, title, source, kind):
        return self._plugin.create_manual(title, source, kind)

    def probe(self, meta, ctx):
        self._plugin._recording_metadata(meta, ctx)

    def cache_path(self, meta, index, url):
        return self._plugin._recording_path(meta, index, url)


class InputPlugin(Plugin):
    id = "input"
    requires = ("settings",)
    provides = ("input",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        self._lock = threading.RLock()
        self._directory_lock = threading.Lock()
        self._course_locks: dict[str, threading.Lock] = {}
        self._courses: dict[str, dict] = {}
        self._tree: list[dict] = []
        self._tree_loaded = False
        self._tree_errors: list[str] = []
        self._classes: dict[str, dict] = {}
        for spec in _INPUT_SETTINGS:
            self._settings.register(spec)
        self._catalog = Catalog(settings=self._settings)
        ctx.events.on("settings.changed", self._settings_changed)
        ctx.register_service("input", InputService(self))

    def teardown(self) -> None:
        self._catalog.close()

    def _settings_changed(self, event):
        if event.get("key") in {"input.canvas_token", "input.canvas_base_url"}:
            with self._directory_lock:
                self._catalog.reset()
                with self._lock:
                    self._tree_loaded = False
                    self._tree = [{**node, "loaded": False} for node in self._tree]

    def resolve_sources(self, meta, ctx):
        if not (meta.get("sources") or meta.get("videos") or meta.get("live_id")):
            meta = {**self._class_metadata(meta["class_id"]), **meta}
        return self._resolve_media(meta, ctx)

    def save_metadata(self, meta):
        root = self._ctx.class_dir(meta["class_id"])
        (root / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def get_tree(self):
        self._load_directory()
        return self._tree_response()

    def _tree_response(self, nodes=None, errors=None):
        with self._lock:
            tree = list(self._tree) if nodes is None else nodes
            errors = list(self._tree_errors) if errors is None else errors
        return {"tree": tree, "classes": self.get_classes(), "errors": errors}

    def get_classes(self):
        with self._lock:
            classes = dict(self._classes)
        for path in sorted((self._ctx.data_dir / "classes").glob("*/meta.json")):
            item = json.loads(path.read_text("utf-8"))
            classes[item["class_id"]] = item
        return [
            {"class_id": class_id, "title": item.get("title", "")}
            for class_id, item in classes.items()
        ]

    def refresh_tree(self):
        self._load_directory(refresh=True)
        return self._tree_response()

    def _load_directory(self, *, refresh=False):
        with self._directory_lock:
            with self._lock:
                if self._tree_loaded and not refresh:
                    return
                previous = {node["course_id"]: node for node in self._tree}
                self._tree = [{**node, "loaded": False} for node in self._tree]
            self._catalog.reset()
            try:
                courses = (
                    self._catalog.list_courses() if self._catalog.has_token() else []
                )
            except InputError as exc:
                with self._lock:
                    self._tree_loaded = True
                    self._tree_errors = [str(exc)]
                return
            nodes = build_tree(courses, {})
            for course, node in zip(courses, nodes):
                course_id = str(course["id"])
                node.update(course_id=course_id, loaded=False)
                if course_id in previous:
                    node["children"] = previous[course_id]["children"]
                    node["live"] = previous[course_id].get("live", False)
            with self._lock:
                self._courses = {str(course["id"]): course for course in courses}
                self._tree = nodes
                self._tree_loaded = True
                self._tree_errors = []

    def get_course_classes(self, course_id):
        course_id = str(course_id)
        self._load_directory()
        with self._lock:
            if course_id not in self._courses:
                raise KeyError("Course not found")
            course_lock = self._course_locks.get(course_id)
            if course_lock is None:
                course_lock = threading.Lock()
                self._course_locks[course_id] = course_lock
        with course_lock:
            with self._lock:
                node = next(
                    (n for n in self._tree if n["course_id"] == course_id), None
                )
                if node is None:
                    raise KeyError("Course not found")
                courses = list(self._courses.values())
            if node["loaded"]:
                return self._tree_response([node], [])
            try:
                recordings = self._catalog.list_recordings(course_id)
                date = datetime.now()
                lives = self._catalog.list_lives(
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
            with self._lock:
                for index, current in enumerate(self._tree):
                    if current is node:
                        self._tree[index] = loaded
                        self._classes.update(classes)
                        return self._tree_response([loaded], [])
                    if current["course_id"] == course_id:
                        return self._tree_response([current], [])
            raise KeyError("Course not found")

    def _class_metadata(self, class_id, *, load=True):
        with self._lock:
            meta = self._classes.get(class_id)
        path = self._ctx.data_dir / "classes" / class_id / "meta.json"
        if path.is_file():
            meta = json.loads(path.read_text("utf-8"))
        if meta is None and load:
            self._load_directory()
            course_id = class_id.rsplit("-", 2)[0]
            with self._lock:
                known_course = course_id in self._courses
            if known_course:
                result = self.get_course_classes(course_id)
                if result["errors"]:
                    raise InputError(result["errors"][0])
            with self._lock:
                meta = self._classes.get(class_id)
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
            devices = self._catalog.get_live_devices(str(meta["live_id"]))
            urls = [str(device["url"]) for device in devices if device.get("url")]
            if urls:
                index = int(self._settings.get("input.live_device"))
                streams = {"main": urls[min(index, len(urls) - 1)]}
                if len(urls) > 1:
                    streams["screen"] = urls[1]
                meta["sources"] = [streams["main"]]
                stream_parts = [streams]
        elif meta.get("videos"):
            resolved = []
            for index, video in enumerate(meta["videos"]):
                if ctx is not None:
                    if ctx.is_cancelled():
                        return meta
                    ctx.report_progress(index, len(meta["videos"]), "sources")
                resolved.append(
                    self._catalog.get_recording_streams(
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

    def create_manual(self, title, source, kind="recording"):
        kind = SourceKind(kind)
        class_id = source_id(source)
        meta = {
            "class_id": class_id,
            "title": title,
            "source_kind": kind,
            "sources": [source],
            "mode": "live" if kind == SourceKind.LIVE else "recording",
        }
        with self._lock:
            self._classes[class_id] = meta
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
                self._ctx.data_dir
                / "classes"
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

    def _recording_path(self, meta, index, url):
        videos = meta.get("videos", [])
        identity = str(videos[index]) if index < len(videos) else url
        return (
            self._ctx.data_dir
            / "classes"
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
                cached = self._recording_path(meta, index, url)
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
