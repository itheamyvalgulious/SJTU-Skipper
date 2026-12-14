"""Logical file authorization shared with the SDK runtime."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path

from core.file_access import path_lock


def checked_path(root: Path, path: Path) -> Path:
    """Reject links below the configured data directory, including broken links."""
    relative = path.relative_to(root)
    if ".." in relative.parts:
        raise ValueError(f"Invalid workspace path: {path}")
    current = path
    for _ in relative.parts:
        if current.is_symlink():
            raise ValueError(f"Invalid workspace path: {path}")
        current = current.parent
    return path


class FileWorkspace:
    def __init__(
        self,
        files: Mapping[str, str | Path] | None = None,
        *,
        readonly: Iterable[str] = (),
    ) -> None:
        self._files: dict[str, Path] = {}
        self._readonly: set[str] = set(readonly)
        for name, path in (files or {}).items():
            self.register(name, path)

    def register(self, name: str, path: str | Path, *, readonly: bool = False) -> None:
        self._validate_name(name)
        target = Path(path).absolute()
        self._check_path(target)
        if "*" in name:
            parent, _, leaf = name.rpartition("/")
            if (
                "*" in parent
                or not leaf.startswith("*.")
                or not leaf[2:]
                or "*" in leaf[2:]
                or "." in leaf[2:]
                or (target.exists() and not target.is_dir())
            ):
                raise ValueError(f"Invalid file selector: {name!r}")
            if any(self._selector(key) == name for key in self._files):
                raise ValueError(f"Overlapping file selector: {name!r}")
        elif self._selector(name) in self._files:
            raise ValueError(f"File overlaps a selector: {name!r}")
        elif target.exists() and not target.is_file():
            raise ValueError(f"Not a regular file: {target}")
        self._files[name] = target
        if readonly:
            self._readonly.add(name)

    @staticmethod
    def _validate_name(name: str) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("File name must be a non-empty string")
        if os.path.isabs(name):
            raise ValueError(f"File name must not be an absolute path: {name!r}")
        if (
            any(part in (".", "..", "") for part in name.split("/"))
            or any(char in name for char in "\\\0:;?[]")
            or name.startswith(("~", "@"))
            or name != name.strip()
        ):
            raise ValueError(f"Invalid logical file name: {name!r}")

    @staticmethod
    def _selector(name: str) -> str:
        parent, slash, leaf = name.rpartition("/")
        _, dot, extension = leaf.rpartition(".")
        return f"{parent}{slash}*.{extension}" if dot else ""

    @staticmethod
    def _check_path(path: Path) -> None:
        if path.is_symlink() or path.resolve() != path:
            raise ValueError(f"Invalid workspace path: {path}")

    def resolve(self, name: str) -> tuple[Path, bool, bool]:
        """Return the target, read-only flag and permission to create or delete."""
        self._validate_name(name)
        if "*" in name:
            raise KeyError(name)
        key = name
        path = self._files.get(key)
        if path is None:
            key = self._selector(name)
            path = self._files.get(key)
            if path is None:
                raise KeyError(name)
            path /= name.rpartition("/")[2]
        self._check_path(path)
        if path.exists() and not path.is_file():
            raise ValueError(f"Not a regular file: {path}")
        readonly = key in self._readonly or name in self._readonly
        return path, readonly, key != name and not readonly

    @property
    def names(self) -> tuple[str, ...]:
        names = []
        for key, path in self._files.items():
            self._check_path(path)
            if "*" not in key:
                if path.is_file():
                    names.append(key)
                continue
            if not path.exists():
                continue
            prefix, suffix = key.split("*")
            for child in path.iterdir():
                if child.name.endswith(suffix) and child.is_file(follow_symlinks=False):
                    name = prefix + child.name
                    if name in self:
                        names.append(name)
        return tuple(names)

    @property
    def readonly(self) -> tuple[str, ...]:
        keys = tuple(name for name in self._files if name in self._readonly)
        if len(keys) == len(self._readonly):
            return keys
        return keys + tuple(
            sorted(
                name
                for name in self._readonly
                if name not in self._files and name in self
            )
        )

    def path(self, name: str) -> Path:
        return self.resolve(name)[0]

    def __contains__(self, name: str) -> bool:
        try:
            self.resolve(name)
        except (KeyError, ValueError):
            return False
        return True

    def to_dict(self) -> dict[str, Path]:
        return dict(self._files)

    def copy(self) -> FileWorkspace:
        """Copy the file map without copying file contents."""
        return FileWorkspace(self._files, readonly=self._readonly)

    def text(self, name: str) -> str:
        try:
            return self.path(name).read_text(encoding="utf-8")
        except (KeyError, FileNotFoundError):
            return ""

    def delete(self, name: str) -> None:
        path, _, mutable = self.resolve(name)
        if not mutable:
            raise PermissionError(f"Cannot delete file: {name}")
        with path_lock(path):
            path.unlink()

    def write(self, name: str, content: str) -> None:
        """Publish application-generated content with an atomic replacement."""
        path, readonly, mutable = self.resolve(name)
        if readonly:
            raise PermissionError(f"File is read-only: {name}")
        with path_lock(path):
            self._check_path(path)
            if not mutable and not path.exists():
                raise FileNotFoundError(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(
                dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
