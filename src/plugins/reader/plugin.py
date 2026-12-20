"""Read notes, chunks, and drafts for a user's class or course."""

from __future__ import annotations

import json
import math
import stat
from pathlib import Path
from typing import Any, Literal

from core.context import require_user_id, user_scope_dir
from core.file_access import path_lock, publication_lock
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import PhaseRecord, Scope
from plugins.prepare.streams import visual_only_state


def _directory(path: Path, data_dir: Path) -> bool:
    return path.is_dir() and path.resolve() == data_dir.resolve() / path.relative_to(
        data_dir
    )


def _documents(directory: Path):
    # Only these paths contain published documents or writer outputs.
    for pattern in ("*.md", "chunks/*/*.md"):
        for path in sorted(directory.glob(pattern)):
            if (
                path.name.startswith(("note_", "chunk_note_"))
                and path.is_file(follow_symlinks=False)
                and _directory(path.parent, directory)
            ):
                yield path


class ReaderService:
    """Expose class and course documents and their content."""

    __slots__ = ("_plugin",)

    def __init__(self, plugin: ReaderPlugin) -> None:
        self._plugin = plugin

    def list_documents(
        self, class_id: str, *, scope_kind: Literal["class", "course"] = "class"
    ) -> dict[str, Any]:
        return self._plugin.list_documents(class_id, scope_kind=scope_kind)

    def get_content(
        self,
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        *,
        step_id: str | None = None,
        scope_kind: Literal["class", "course"] = "class",
    ) -> dict[str, Any]:
        return self._plugin.get_content(
            class_id,
            source_kind,
            phase,
            path,
            step_id=step_id,
            scope_kind=scope_kind,
        )


class ReaderPlugin(Plugin):
    id = "reader"
    permissions = (
        PermissionSpec("reader.document.read", "阅读笔记和草稿", Decision.ALLOW),
    )
    requires: tuple[str, ...] = ()
    provides = ("reader",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        ctx.register_service("reader", ReaderService(self))

    def list_documents(
        self, class_id: str, *, scope_kind: Literal["class", "course"] = "class"
    ) -> dict[str, Any]:
        scope = Scope(kind=scope_kind, id=class_id)
        return self._list_documents(require_user_id(), scope)

    def _list_documents(self, uid: str, scope: Scope) -> dict[str, Any]:
        root = user_scope_dir(self.ctx.data_dir, scope.kind, scope.id, uid) / "phases"
        visual_only, visual_reason = False, ""
        if scope.kind == "course" and not self.ctx.can("semester.review.read"):
            raise PermissionError("semester.review.read")
        if scope.kind == "class" and _directory(root / "prepare", self.ctx.data_dir):
            prepare = root / "prepare"
            if not any(
                (prepare / name).is_symlink()
                for name in ("transcript.jsonl", "visual.jsonl", "stream_status.json")
            ):
                visual_only, visual_reason = visual_only_state(prepare)

        result: dict[str, Any] = {
            "published": [],
            "chunks": [],
            "drafts": [],
            "visual_only": visual_only,
            "visual_only_reason": visual_reason,
        }
        phases = {
            phase.phase: phase
            for phase in self.ctx.scheduler.user_snapshot(uid).phases
            if phase.scope == scope
        }
        outputs = ("semester",) if scope.kind == "course" else ("note", "prepare")
        for name in outputs:
            phase_root = root / name
            if not _directory(phase_root, self.ctx.data_dir):
                continue
            for path in _documents(phase_root):
                relative = path.relative_to(phase_root).as_posix()
                kind = (
                    "chunk"
                    if relative.startswith("chunks/")
                    or path.stem.startswith("chunk_note_")
                    else "published"
                )
                item = self._document_item(relative, phase_root.name, kind)
                if kind == "chunk":
                    self._document_timing(item, path, phases.get(phase_root.name))
                result["chunks" if kind == "chunk" else "published"].append(item)

        saved = root / "note" / ".drafts" / "write"
        persistent = scope.kind == "class" and _directory(saved, self.ctx.data_dir)
        if persistent:
            for path in _documents(saved):
                item = self._document_item(f".drafts/write/{path.name}", "note", "draft")
                item["step_id"] = "write"
                result["drafts"].append(item)
        drafts = self.ctx.data_dir / "tmp" / uid / scope.kind / scope.id
        for name in outputs:
            phase_root = drafts / name
            if not _directory(phase_root, self.ctx.data_dir):
                continue
            for step_root in sorted(phase_root.glob("*-*")):
                if persistent and name == "note" and step_root.name.startswith("write-"):
                    continue
                if not step_root.is_dir(follow_symlinks=False):
                    continue
                for path in _documents(step_root):
                    relative = path.relative_to(step_root).as_posix()
                    if (
                        relative.startswith("chunks/")
                        and (root / phase_root.name / relative).is_file()
                    ):
                        continue
                    item = self._document_item(
                        f"{step_root.name}/{relative}", phase_root.name, "draft"
                    )
                    item["step_id"] = step_root.name.rsplit("-", 1)[0]
                    self._document_timing(item, path, phases.get(phase_root.name))
                    result["drafts"].append(item)
        return result

    @staticmethod
    def _document_timing(
        item: dict[str, Any], path: Path, phase: PhaseRecord | None
    ) -> None:
        interval_path = path.parent / "interval.json"
        interval = {}
        if interval_path.is_file(follow_symlinks=False):
            try:
                interval = json.loads(interval_path.read_text("utf-8"))
            except (OSError, ValueError):
                # A live writer can publish or discard this draft during enumeration.
                pass
        if not interval and phase is not None:
            step = next(
                (
                    step
                    for group in phase.groups
                    for step in group.steps
                    if step.id == item.get("step_id") or item["path"] in step.writes
                ),
                None,
            )
            interval = step.meta if step is not None else {}
        if (
            not isinstance(interval, dict)
            or not all(
                type(value) in (float, int) and 0 <= value < math.inf
                for value in (interval.get("start"), interval.get("end"))
            )
            or interval["end"] < interval["start"]
        ):
            return
        start, end = interval["start"], interval["end"]
        item.update(start=start, end=end)
        parts = phase.meta.get("parts", []) if phase is not None else []
        if not parts:
            parts = [{"start": 0, "end": end}]
        item["video_ranges"] = [
            {
                "video_number": index + 1,
                "start": max(start, part["start"]) - part["start"],
                "end": min(end, part["end"]) - part["start"],
            }
            for index, part in enumerate(parts)
            if start < part["end"] and part["start"] < end
        ]

    @staticmethod
    def _graph_versions(directory: Path) -> dict[str, str]:
        versions: dict[str, str] = {}
        if directory.is_symlink():
            return versions
        for graph in directory.glob("*.svg"):
            try:
                info = graph.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                versions[f"tikz-graphs/{graph.name}"] = str(info.st_mtime_ns)
        return versions

    @staticmethod
    def _document_item(path: str, phase: str, kind: str) -> dict[str, Any]:
        title = Path(path).stem
        return {
            "key": f"{phase}:{path}",
            "title": title,
            "path": path,
            "phase": phase,
            "source_kind": kind,
        }

    def get_content(
        self,
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        *,
        step_id: str | None = None,
        scope_kind: Literal["class", "course"] = "class",
    ) -> dict[str, Any]:
        scope = Scope(kind=scope_kind, id=class_id)
        uid = require_user_id()
        documents = self._list_documents(uid, scope)
        if not any(
            item["path"] == path
            and item["phase"] == phase
            and item["source_kind"] == source_kind
            and item.get("step_id") == step_id
            for group in ("published", "chunks", "drafts")
            for item in documents[group]
        ):
            raise ValueError("Unknown reader document")
        scope_root = user_scope_dir(self.ctx.data_dir, scope.kind, scope.id, uid)
        if source_kind == "draft" and not path.startswith(".drafts/write/"):
            resolved = (
                self.ctx.data_dir / "tmp" / uid / scope.kind / scope.id / phase / path
            )
        else:
            resolved = scope_root / "phases" / phase / path
        with publication_lock(resolved.parent), path_lock(resolved):
            if not _directory(
                resolved.parent, self.ctx.data_dir
            ) or not resolved.is_file(follow_symlinks=False):
                raise ValueError("Unknown reader document")
            try:
                content = resolved.read_text("utf-8")
            except FileNotFoundError:
                raise ValueError("Unknown reader document") from None
            graph_versions = {}
            if phase == "note" and (
                source_kind == "published"
                or (source_kind == "draft" and step_id == "write")
            ):
                graph_versions = self._graph_versions(resolved.parent / "tikz-graphs")
        qa_path = scope_root / "phases" / "ask" / "qa.json"
        qa_items = []
        if (
            scope.kind == "class"
            and source_kind != "draft"
            and self.ctx.can("ask.question.read")
            and _directory(qa_path.parent, self.ctx.data_dir)
        ):
            with path_lock(qa_path):
                if qa_path.is_file(follow_symlinks=False):
                    items = json.loads(qa_path.read_text("utf-8"))
                    qa_items = [
                        item for item in items if item.get("target_path") == path
                    ]
        return {
            "markdown": content,
            "graph_versions": graph_versions,
            "qa_items": qa_items,
            "readonly": source_kind == "draft",
        }
