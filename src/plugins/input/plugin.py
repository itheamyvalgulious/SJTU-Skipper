from __future__ import annotations

import json
import math
import shutil
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from zoneinfo import ZoneInfo

from core.context import (
    require_user_id,
    user_classes_dir,
    user_context,
    user_courses_dir,
    user_root_dir,
)
from core.lecture import source_id
from core.media import SourceKind
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import Scope
from core.scheduler.models import ProcessError
from core.settings_spec import SettingsSpec, SettingType
from integrations.sjtu_canvas import InputError

from .catalog import Catalog
from .remote_url import friendly_remote_media_error
from .tree import build_tree


def owned_upload(data_dir: Path, user_id: str, source: str) -> Path:
    root = user_root_dir(data_dir, user_id).resolve() / "uploads"
    path = Path(source).expanduser().resolve()
    if not path.is_relative_to(root) or path == root:
        raise PermissionError("The recording is outside the user's upload directory.")
    return path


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

    def reset_account(self, uid: str) -> None:
        self._plugin.reset_account(uid)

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

    def delete_course(self, course_id: str):
        return self._plugin.delete_course(course_id)

    def list_courses(self) -> list[dict[str, str]]:
        return self._plugin.list_courses()

    def get_course_name(self, course_id: str) -> str:
        return self._plugin.get_course_name(course_id)

    def has_canvas_token(self) -> bool:
        return self._plugin.has_canvas_token()

    def list_course_files(self, course_id: str) -> list[dict[str, Any]]:
        return self._plugin.list_course_files(course_id)

    def download_course_files(
        self,
        course_id: str,
        output_dir: Path | str,
        *,
        force: bool = False,
        file_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        return self._plugin.download_course_files(
            course_id, output_dir, force=force, file_ids=file_ids
        )


class InputPlugin(Plugin):
    id = "input"
    permissions = (
        PermissionSpec("input.course.read", "查看课程和课次", Decision.ALLOW),
        PermissionSpec("input.course.refresh", "刷新课程", Decision.ALLOW),
        PermissionSpec("input.media.read", "查看课程媒体", Decision.ALLOW),
        PermissionSpec("input.recording.upload", "上传录像", Decision.ALLOW),
        PermissionSpec("input.course.delete", "删除课程", Decision.ALLOW),
    )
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
        ctx.register_service("input", InputService(self))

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
                    lambda: self._ctx.require("central_db").get_canvas_credentials(uid)
                )
                state = _UserInputState(catalog=catalog)
                self._user_states[uid] = state
            return state

    def teardown(self) -> None:
        with self._lock:
            states, self._user_states = self._user_states, {}
        for state in states.values():
            state.catalog.close()

    def reset_account(self, uid: str) -> None:
        with self._lock:
            state = self._user_states.pop(uid, None)
        if state:
            state.catalog.close()

    def resolve_sources(self, meta, ctx):
        with user_context(ctx.user_id):
            if not (meta.get("sources") or meta.get("videos") or meta.get("live_id")):
                meta = {**self._class_metadata(meta["class_id"]), **meta}
            return self._resolve_media(meta, ctx)

    def save_metadata(self, meta, *, user_id: str):
        class_id = Scope(id=meta["class_id"]).id
        root = self._ctx.class_dir(class_id, user_id=user_id)
        with NamedTemporaryFile(
            dir=root, mode="w", encoding="utf-8", delete=False
        ) as output:
            temporary = Path(output.name)
            try:
                json.dump(meta, output, ensure_ascii=False)
                output.close()
                temporary.replace(root / "meta.json")
            finally:
                temporary.unlink(missing_ok=True)

    def _default_course_info(self, uid: str) -> tuple[str, str] | None:
        db = self._ctx.service("central_db")
        if db is None:
            return None
        user = db.get_user(uid)
        if not user:
            return None
        name = str(user.get("display_name") or user.get("login_id") or uid).strip()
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
        db = self._ctx.service("central_db")
        user = db.get_user(uid) if db is not None else None
        is_email_user = bool(user and user.get("auth_mode") == "email")
        course_id, label = info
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
        if not is_email_user and not children:
            return None
        self._register_scope(
            uid, "course", course_id, {"name": label, "is_default": True}
        )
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
        if not self._ctx.can("input.media.read"):
            tree = [
                {
                    **node,
                    "children": [
                        self._summary_child(child) for child in node["children"]
                    ],
                }
                for node in tree
            ]
        return {"tree": tree, "classes": self.get_classes(), "errors": errors}

    @staticmethod
    def _summary_child(child):
        action = child["action"]
        value = action["value"]
        summary = {
            key: value[key]
            for key in (
                "id",
                "kind",
                "course",
                "name",
                "label",
                "class_begin",
                "class_end",
            )
            if key in value
        }
        return {**child, "action": {**action, "value": summary}}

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
                if isinstance(item, dict) and item.get("class_id") == path.parent.name:
                    classes[item["class_id"]] = item
        return [
            {
                "class_id": class_id,
                "title": item.get("title", ""),
                "course_id": str(item.get("course_id") or ""),
            }
            for class_id, item in classes.items()
        ]

    def _collect_course_names(self, uid: str) -> dict[str, str]:
        courses_by_id: dict[str, str] = {}

        def upsert(cid: Any, name: Any) -> None:
            key = str(cid or "").strip()
            if not key:
                return
            label = str(name or "").strip()
            prev = courses_by_id.get(key)
            if prev is None or ((prev == "" or prev == key) and label and label != key):
                courses_by_id[key] = label or key

        st = self._state(uid)
        with st.lock:
            for cid, course in st.courses.items():
                upsert(cid, course.get("name"))
            for node in st.tree:
                upsert(node.get("course_id"), node.get("label"))

        default_node = self._build_default_course_node(uid)
        if default_node is not None:
            upsert(default_node.get("course_id"), default_node.get("label"))

        db = self._ctx.service("central_db")
        if db is not None:
            for scope in db.list_scopes(uid, scope_kind="course"):
                meta = scope.get("meta") if isinstance(scope.get("meta"), dict) else {}
                upsert(scope.get("scope_id"), meta.get("name"))

        classes_root = user_classes_dir(self._ctx.data_dir, uid)
        if classes_root.is_dir():
            for path in sorted(classes_root.glob("*/meta.json")):
                try:
                    item = json.loads(path.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(item, dict) and item.get("course_id"):
                    upsert(item.get("course_id"), item.get("name"))

        for cls in self.get_classes():
            if cls.get("course_id"):
                upsert(cls["course_id"], "")

        return courses_by_id

    def list_courses(self) -> list[dict[str, str]]:
        uid = require_user_id()
        return [
            {"course_id": cid, "name": name}
            for cid, name in self._collect_course_names(uid).items()
        ]

    def get_course_name(self, course_id: str) -> str:
        uid = require_user_id()
        cid = str(course_id or "").strip()
        if not cid:
            return ""
        return self._collect_course_names(uid).get(cid, cid)

    def has_canvas_token(self) -> bool:
        return self._state().catalog.has_token()

    def list_course_files(self, course_id: str) -> list[dict[str, Any]]:
        return self._state().catalog.list_course_files(course_id)

    def download_course_files(
        self,
        course_id: str,
        output_dir: Path | str,
        *,
        force: bool = False,
        file_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        return self._state().catalog.download_course_files(
            course_id, output_dir, force=force, file_ids=file_ids
        )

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
                courses = st.catalog.list_courses() if st.catalog.has_token() else []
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
                            "label": self.get_course_name(course_id),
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
                node = next((n for n in st.tree if n["course_id"] == course_id), None)
                if node is None:
                    raise KeyError("Course not found")
                courses = list(st.courses.values())
            if node["loaded"]:
                return self._tree_response([node], [])
            try:
                recordings = st.catalog.list_recordings(course_id)
                date = datetime.now(ZoneInfo("Asia/Shanghai"))
                lives = st.catalog.list_lives(
                    (date - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"),
                    (date + timedelta(days=1)).strftime("%Y-%m-%d 23:59:59"),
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
        Scope(id=class_id)
        uid = require_user_id()
        st = self._state(uid)
        with st.lock:
            meta = st.classes.get(class_id)
        path = user_classes_dir(self._ctx.data_dir, uid) / class_id / "meta.json"
        if path.is_file():
            saved = json.loads(path.read_text("utf-8"))
            if saved.get("class_id") != class_id:
                raise ValueError("The recording belongs to a different class.")
            meta = saved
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
        if not self._ctx.can("input.media.read"):
            meta = self._class_metadata(class_id, load=False)
            return {
                key: meta[key]
                for key in (
                    "class_id",
                    "title",
                    "course_id",
                    "source_kind",
                    "kind",
                    "mode",
                    "duration",
                )
                if key in meta
            }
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
            meta["sources"] = []
            if urls:
                index = max(0, int(self._settings.get("input.live_device")))
                streams = {"main": urls[min(index, len(urls) - 1)]}
                screen = next(
                    (
                        str(device["url"])
                        for device in devices
                        if device.get("url") and str(device.get("view_num")) == "2"
                    ),
                    urls[1] if len(urls) > 1 else "",
                )
                if screen and screen != streams["main"]:
                    streams["screen"] = screen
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
                    catalog.get_recording_streams(str(meta["course_id"]), str(video))
                )
            if ctx is not None:
                ctx.report_progress(len(resolved), len(resolved), "sources")
            for item in resolved:
                main = item.get("1") or next(filter(None, item.values()), "")
                streams = {"main": main}
                if item.get("2") and item["2"] != main:
                    streams["screen"] = item["2"]
                stream_parts.append(streams)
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
        uid = require_user_id()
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
        }
        if not source.startswith(("http://", "https://")):
            meta["sources"] = [str(owned_upload(self._ctx.data_dir, uid, source))]
        if effective_course_id:
            Scope(kind="course", id=effective_course_id)
            meta["course_id"] = effective_course_id
            if default_info is not None and effective_course_id == default_info[0]:
                self._set_default_course_deleted(uid, False)
                self._register_scope(
                    uid,
                    "course",
                    effective_course_id,
                    {"name": default_info[1], "is_default": True},
                )
            elif (
                db := self._ctx.service("central_db")
            ) is not None and not db.owns_scope(uid, "course", effective_course_id):
                raise PermissionError("The course does not belong to this user.")
        state = self._state(uid)
        with state.lock:
            state.classes[class_id] = meta
        return dict(meta)

    def delete_course(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        cid_str = str(course_id).strip()
        default_info = self._default_course_info(uid)
        if default_info is None or cid_str != default_info[0]:
            raise PermissionError("仅允许删除默认课程。")

        st = self._state(uid)
        db = self._ctx.service("central_db")
        target_classes = [
            item["class_id"]
            for item in self.get_classes()
            if item.get("course_id") == cid_str
        ]
        target_set = set(target_classes)
        for phase in self._ctx.scheduler.user_snapshot(uid).phases:
            if phase.state != "completed" and (
                phase.class_id in target_set or phase.course_id == cid_str
            ):
                self._ctx.scheduler.cancel_phase(phase.scope, phase.phase, user_id=uid)

        classes_root = user_classes_dir(self._ctx.data_dir, uid)
        for class_id in target_classes:
            meta_path = classes_root / class_id / "meta.json"
            with st.lock:
                meta = st.classes.get(class_id, {})
            if meta_path.is_file():
                meta = json.loads(meta_path.read_text("utf-8"))
            for source in meta.get("sources", []):
                if not source.startswith(("http://", "https://")):
                    try:
                        upload = owned_upload(self._ctx.data_dir, uid, source)
                    except PermissionError:
                        continue
                    if upload.is_file():
                        upload.unlink(missing_ok=True)
            if (classes_root / class_id).exists():
                shutil.rmtree(classes_root / class_id)
            with st.lock:
                st.classes.pop(class_id, None)
            if db is not None:
                db.delete_scope(uid, "class", class_id)

        course_dir = user_courses_dir(self._ctx.data_dir, uid) / cid_str
        if course_dir.exists():
            shutil.rmtree(course_dir)
        if db is not None:
            db.delete_scope(uid, "course", cid_str)
        self._set_default_course_deleted(uid, True)
        with st.lock:
            st.tree = [node for node in st.tree if node.get("course_id") != cid_str]
        return {
            "ok": True,
            "course_id": cid_str,
            "deleted_classes": target_classes,
        }

    def recording_path(self, class_id: str, video_number: int) -> Path:
        """Return a local main recording without resolving or downloading media."""
        if type(video_number) is not int or video_number < 1:
            raise ValueError("Invalid video number")
        meta = self._class_metadata(class_id, load=False)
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
                else owned_upload(self._ctx.data_dir, require_user_id(), source)
            )
        if not path.is_file() or not path.stat().st_size or path.suffix == ".part":
            raise FileNotFoundError("Recording unavailable")
        return path

    def _recording_path(self, meta, index, url, *, user_id: str | None = None):
        videos = meta.get("videos", [])
        identity = str(videos[index]) if index < len(videos) else url
        return (
            user_classes_dir(self._ctx.data_dir, user_id)
            / Scope(id=meta["class_id"]).id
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
            is_remote = url.startswith(("http://", "https://"))
            probe_url = url
            if is_remote:
                cached = self._recording_path(meta, index, url, user_id=ctx.user_id)
                if cached.is_file() and cached.stat().st_size:
                    probe_url = str(cached)
            try:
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
            except ProcessError as exc:
                if is_remote:
                    detail = (exc.stderr or "").strip() or str(exc)
                    raise RuntimeError(
                        friendly_remote_media_error("无法从该远程 URL 解析视频信息", detail)
                    ) from exc
                raise
            if ctx.is_cancelled():
                return
            try:
                info = json.loads(result.stdout)["format"]
                duration = float(info["duration"])
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                if is_remote:
                    raise RuntimeError(
                        friendly_remote_media_error("无法从该远程 URL 解析视频时长", str(exc))
                    ) from exc
                raise
            if not math.isfinite(duration) or duration <= 0:
                if is_remote:
                    raise ValueError(
                        friendly_remote_media_error("远程视频时长无效", "duration <= 0")
                    )
                raise ValueError("The recording duration must be positive")
            try:
                bit_rate = float(info.get("bit_rate") or 0)
            except (ValueError, TypeError):
                bit_rate = 0
            if not math.isfinite(bit_rate) or bit_rate <= 0:
                bit_rate = 2_000_000
            parts.append(
                {
                    "url": url,
                    "index": index,
                    "start": position,
                    "end": position + duration,
                    "bit_rate": bit_rate,
                }
            )
            position += duration
        ctx.report_progress(len(parts), len(parts), "sources")
        meta["parts"], meta["duration"] = parts, position


_INPUT_SETTINGS = [
    SettingsSpec(
        key="input.live_device",
        label="默认设备索引",
        type=SettingType.SELECT,
        default="0",
        group="直播",
        options=("0", "1", "2", "3"),
    ),
]
