"""Read notes, chunks, and drafts for a user's class or course."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

from core.context import require_user_id, user_scope_dir
from core.file_access import path_lock, publication_lock
from core.plugin import Plugin, PluginContext
from core.scheduler import PhaseRecord, Scope, coerce_scope


class ReaderService:
    """Expose class and course documents and their content."""

    __slots__ = ("_plugin",)

    def __init__(self, plugin: ReaderPlugin) -> None:
        self._plugin = plugin

    def list_documents(
        self, class_id: str, *, scope_kind: str = "class"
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
        scope_kind: str = "class",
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
    requires: tuple[str, ...] = ()
    provides = ("reader",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        ctx.register_service("reader", ReaderService(self))

    @staticmethod
    def _detect_visual_only(scope_root: Path) -> tuple[bool, str]:
        for candidate in (
            scope_root / "phases" / "note" / "source_meta.json",
            scope_root / "phases" / "prepare" / "stream_status.json",
        ):
            if candidate.is_file():
                try:
                    data = json.loads(candidate.read_text("utf-8"))
                    if isinstance(data, dict) and data.get("visual_only"):
                        return True, str(data.get("reason") or "stt_unavailable")
                except (OSError, ValueError):
                    continue
        prep = scope_root / "phases" / "prepare"
        visual_file = prep / "visual.jsonl"
        transcript_file = prep / "transcript.jsonl"
        if visual_file.is_file() and visual_file.stat().st_size > 0:
            if not transcript_file.is_file() or transcript_file.stat().st_size == 0:
                return True, "no_transcript"
        return False, ""

    def list_documents(
        self, class_id: str, *, scope_kind: str = "class"
    ) -> dict[str, Any]:
        scope = coerce_scope(class_id, scope_kind=scope_kind)
        return self._list_documents(require_user_id(), scope)

    def _list_documents(self, uid: str, scope: Scope) -> dict[str, Any]:
        scope_root = user_scope_dir(self.ctx.data_dir, scope.kind, scope.id, uid)
        visual_only, visual_reason = False, ""
        if scope.kind == "class":
            visual_only, visual_reason = self._detect_visual_only(scope_root)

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
        root = scope_root / "phases"
        for phase_root in sorted(root.iterdir()) if root.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for path in sorted(phase_root.rglob("*.md")):
                if not path.name.startswith(("note_", "chunk_note_")):
                    continue
                relative = path.relative_to(phase_root).as_posix()
                if relative.startswith("_staging/"):
                    continue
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

        drafts = self.ctx.data_dir / "tmp" / uid / scope.kind / scope.id
        for phase_root in sorted(drafts.iterdir()) if drafts.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for step_root in sorted(phase_root.iterdir()):
                if not step_root.is_dir():
                    continue
                for path in sorted(step_root.rglob("*.md")):
                    if not path.name.startswith(("note_", "chunk_note_")):
                        continue
                    relative = path.relative_to(step_root).as_posix()
                    if relative.startswith(("_deps/", "_scopes/", "_staging/")):
                        continue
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
        if interval_path.is_file():
            interval = json.loads(interval_path.read_text("utf-8"))
        elif phase is not None:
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
        else:
            interval = {}
        if "start" not in interval or interval.get("end") is None:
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
        scope_kind: str = "class",
    ) -> dict[str, Any]:
        scope = coerce_scope(class_id, scope_kind=scope_kind)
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
        if source_kind == "draft":
            resolved = (
                self.ctx.data_dir / "tmp" / uid / scope.kind / scope.id / phase / path
            )
        else:
            resolved = scope_root / "phases" / phase / path
        with publication_lock(resolved.parent), path_lock(resolved):
            content = resolved.read_text("utf-8")
            graph_versions = {}
            if phase == "note" and (
                source_kind == "published"
                or (source_kind == "draft" and step_id == "write")
            ):
                graph_versions = self._graph_versions(resolved.parent / "tikz-graphs")
        qa_path = scope_root / "phases" / "ask" / "qa.json"
        qa_items = []
        if qa_path.is_file():
            with path_lock(qa_path):
                stored = json.loads(qa_path.read_text("utf-8"))
            items = stored if isinstance(stored, list) else stored.get("items", [])
            qa_items = [item for item in items if item.get("target_path") == path]
        return {
            "markdown": content,
            "graph_versions": graph_versions,
            "qa_items": qa_items,
            "readonly": source_kind == "draft",
        }
