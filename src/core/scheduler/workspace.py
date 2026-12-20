from __future__ import annotations

import errno
import fcntl
import os
import shutil
import uuid
from pathlib import Path
from typing import Self

from core.context import require_user_id, user_scope_dir, validate_user_id
from core.file_access import path_lock
from core.workspace import checked_path

from .models import (
    FileSpec,
    PhaseKey,
    Scope,
    _validate_single_component,
    normalize_rel_path,
)

FICLONE = 0x40049409


def coerce_scope(target: Scope | str) -> Scope:
    return target if isinstance(target, Scope) else Scope(id=target)


class PhaseWorkspace:
    def __init__(
        self,
        data_dir: Path,
        scope_or_class_id: Scope | str,
        phase: str,
        *,
        user_id: str | None = None,
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        PhaseKey(user_id=uid, scope=scope, phase=phase)
        self.user_id = uid
        self.scope = scope
        self.phase = phase
        self.data_dir = Path(data_dir)
        self.workspace_dir = (
            user_scope_dir(data_dir, scope.kind, scope.id, uid) / "phases" / phase
        )

    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    def resolve(self, rel_path: str) -> Path:
        return checked_path(
            self.data_dir, self.workspace_dir / normalize_rel_path(rel_path)
        )

    def clear(self) -> None:
        checked_path(self.data_dir, self.workspace_dir)
        if self.workspace_dir.exists():
            for child in self.workspace_dir.iterdir():
                if child.is_dir(follow_symlinks=False):
                    shutil.rmtree(child)
                else:
                    child.unlink()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def list_files(self) -> list[str]:
        checked_path(self.data_dir, self.workspace_dir)
        if not self.workspace_dir.exists():
            return []
        return sorted(
            path.relative_to(self.workspace_dir).as_posix()
            for path in self.workspace_dir.rglob("*")
            if path.is_file(follow_symlinks=False)
        )


class StepWorkspace:
    def __init__(
        self,
        data_dir: Path,
        scope_or_class_id: Scope | str,
        phase: str,
        step_id: str,
        reads: tuple[FileSpec, ...] = (),
        *,
        user_id: str | None = None,
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        PhaseKey(user_id=uid, scope=scope, phase=phase)
        self.data_dir = Path(data_dir)
        self.user_id = uid
        self.scope = scope
        self.phase = phase
        self.step_id = _validate_single_component(step_id, "Step id")
        self.reads = reads
        self.tmp_dir = (
            self.data_dir
            / "tmp"
            / uid
            / scope.kind
            / scope.id
            / phase
            / f"{step_id}-{uuid.uuid4().hex[:8]}"
        )
        self.phase_dir = (
            user_scope_dir(self.data_dir, scope.kind, scope.id, uid) / "phases" / phase
        )
        self._replace_dirs: set[str] = set()
        self._draft_outputs: set[str] = set()
        self._draft_committed = False
        self._prepared = False
        self._admitting = True

    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    def __enter__(self) -> Self:
        return self.prepare()

    def prepare(self) -> StepWorkspace:
        if self._prepared:
            return self
        self._admitting = False
        checked_path(self.data_dir, self.tmp_dir).mkdir(parents=True)
        try:
            for spec in self.reads:
                target_scope = spec.scope or self.scope
                cross_scope = target_scope != self.scope
                src = self._source_path(spec.phase, spec.path, scope=target_scope)
                dst = self._staged_path(spec.phase, spec.path, scope=target_scope)
                is_directory = src.is_dir(follow_symlinks=False)
                files = src.rglob("*") if is_directory else (src,)
                if is_directory:
                    dst.mkdir(parents=True, exist_ok=True)
                for source in files:
                    target = dst / source.relative_to(src) if is_directory else dst
                    if source.is_dir(follow_symlinks=False):
                        target.mkdir(parents=True, exist_ok=True)
                    elif source.is_file(follow_symlinks=False):
                        self._clone_file(source, target)
                        if cross_scope or spec.phase != self.phase:
                            target.chmod(0o444)
        except Exception:
            self.cleanup()
            raise
        self._prepared = True
        return self

    def _source_path(self, phase: str, rel: str, *, scope: Scope | None = None) -> Path:
        eff_scope = scope or self.scope
        return checked_path(
            self.data_dir,
            user_scope_dir(self.data_dir, eff_scope.kind, eff_scope.id, self.user_id)
            / "phases"
            / phase
            / rel,
        )

    def _staged_path(self, phase: str, rel: str, *, scope: Scope | None = None) -> Path:
        eff_scope = scope or self.scope
        if eff_scope != self.scope:
            root = self.tmp_dir / "_scopes" / eff_scope.kind / eff_scope.id / phase
        elif phase == self.phase and rel.split("/", 1)[0] in self._draft_outputs:
            root = self.phase_dir / ".drafts" / self.step_id
        elif phase == self.phase:
            root = self.tmp_dir
        else:
            root = self.tmp_dir / "_deps" / phase
        return checked_path(self.data_dir, root / rel)

    def path(
        self,
        rel_path: str,
        *,
        phase: str | None = None,
        scope: Scope | None = None,
    ) -> Path:
        """Resolve inputs before admission without copies. Quota functions must only read."""
        rel = normalize_rel_path(rel_path)
        input_phase = (
            self.phase
            if phase is None
            else _validate_single_component(phase, "Phase name")
        )
        eff_scope = scope or self.scope
        if self._admitting:
            for spec in self.reads:
                spec_scope = spec.scope or self.scope
                if (
                    spec_scope == eff_scope
                    and spec.phase == input_phase
                    and (rel == spec.path or rel.startswith(spec.path + "/"))
                ):
                    return self._source_path(input_phase, rel, scope=eff_scope)
        return self._staged_path(input_phase, rel, scope=eff_scope)

    def read_path(self, spec: FileSpec) -> Path:
        return self.path(spec.path, phase=spec.phase, scope=spec.scope)

    @staticmethod
    def _clone_file(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with src.open("rb") as source, dst.open("wb") as target:
                fcntl.ioctl(target.fileno(), FICLONE, source.fileno())
        except OSError as exc:
            if dst.exists():
                dst.unlink()
            if exc.errno not in (
                errno.EOPNOTSUPP,
                errno.EXDEV,
                errno.EINVAL,
                errno.ENOTTY,
                errno.ENOSYS,
                errno.EPERM,
            ):
                raise
            shutil.copyfile(src, dst)
            shutil.copystat(src, dst)

    def persist_draft(self, outputs: tuple[str, ...]) -> None:
        """Route selected writer outputs to durable storage until publication."""
        root = checked_path(self.data_dir, self.phase_dir / ".drafts" / self.step_id)
        root.mkdir(parents=True, exist_ok=True)
        for name in outputs:
            _validate_single_component(name, "Draft output")
            source = self.path(name)
            target = checked_path(self.data_dir, root / name)
            if not target.exists() and source.exists():
                if source.is_dir():
                    self._replace_directory(source, target)
                else:
                    self._publish_file(source, target)
            self._draft_outputs.add(name)

    def replace_directory_on_commit(self, rel_path: str) -> None:
        """Replace only direct regular files if writes includes this directory."""
        self._replace_dirs.add(normalize_rel_path(rel_path))

    def commit(self, writes: tuple[str, ...]) -> None:
        """Publish writes strictly inside the current (user_id, scope, phase) workspace."""
        for rel_path in writes:
            rel = normalize_rel_path(rel_path)
            source = self._staged_path(self.phase, rel, scope=self.scope)
            target = checked_path(self.data_dir, self.phase_dir / rel)
            if source.is_dir():
                if rel in self._replace_dirs:
                    self._replace_directory(source, target)
                    continue
                target.mkdir(parents=True, exist_ok=True)
                for child in source.rglob("*"):
                    if child.is_symlink():
                        raise ValueError(f"Invalid workspace path: {child}")
                    destination = checked_path(
                        self.data_dir, target / child.relative_to(source)
                    )
                    if child.is_dir():
                        destination.mkdir(parents=True, exist_ok=True)
                    elif child.is_file():
                        self._publish_file(child, destination)
            elif source.is_file():
                self._publish_file(source, target)
        if self._draft_outputs and self._draft_outputs.issubset(writes):
            self._draft_committed = True

    def _replace_directory(self, source: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        published = set()
        for child in source.iterdir():
            if child.is_file(follow_symlinks=False):
                destination = checked_path(self.data_dir, target / child.name)
                self._publish_file(child, destination)
                published.add(child.name)
        for child in target.iterdir():
            if child.name not in published and child.is_file(follow_symlinks=False):
                with path_lock(child):
                    child.unlink(missing_ok=True)

    def _publish_file(self, source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        with path_lock(target):
            temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            try:
                self._clone_file(source, temp)
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)

    def read_draft(self, rel_path: str) -> bytes | None:
        path = self._staged_path(self.phase, normalize_rel_path(rel_path))
        try:
            return path.read_bytes() if path.is_file() else None
        except FileNotFoundError:
            return None

    def cleanup(self) -> None:
        self._admitting = False
        self._prepared = False
        try:
            checked_path(self.data_dir, self.tmp_dir)
        except ValueError:
            return
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        if self._draft_committed:
            root = checked_path(self.data_dir, self.phase_dir / ".drafts" / self.step_id)
            shutil.rmtree(root, ignore_errors=True)

    def __exit__(self, *_: object) -> None:
        self.cleanup()
