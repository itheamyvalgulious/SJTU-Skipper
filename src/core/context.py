"""Per-request / per-worker user context propagation and user directory helpers."""

from __future__ import annotations

import re
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_USER_ID_RE = re.compile(r"^[A-Za-z0-9-]+$")

_current_user_id: ContextVar[str | None] = ContextVar("skipper_user_id", default=None)


def validate_user_id(user_id: str) -> str:
    """Validate that *user_id* is a safe path component without underscores.

    Keeping ``user_id`` free of underscores guarantees that BYOK LLM namespaces
    ``u<user_id>_<provider>`` split unambiguously on the first underscore.
    """
    value = str(user_id or "").strip()
    if not value or value in {".", ".."} or not _USER_ID_RE.match(value):
        raise ValueError(f"Invalid user_id: {user_id!r}")
    return value


def get_current_user_id() -> str | None:
    return _current_user_id.get()


def require_user_id() -> str:
    current = _current_user_id.get()
    if current is not None:
        return current
    raise PermissionError("Authentication required: no user_id in current context")


@contextmanager
def user_context(user_id: str | None) -> Generator[str | None]:
    """Bind *user_id* to the current async task or worker thread execution scope."""
    normalized = validate_user_id(user_id) if user_id is not None else None
    token = _current_user_id.set(normalized)
    try:
        yield normalized
    finally:
        _current_user_id.reset(token)


def user_root_dir(data_dir: Path, user_id: str | None = None) -> Path:
    uid = validate_user_id(user_id) if user_id is not None else require_user_id()
    return Path(data_dir) / "users" / uid


def user_settings_path(data_dir: Path, user_id: str | None = None) -> Path:
    return user_root_dir(data_dir, user_id) / "settings.json"


def user_classes_dir(data_dir: Path, user_id: str | None = None) -> Path:
    return user_root_dir(data_dir, user_id) / "classes"


def user_courses_dir(data_dir: Path, user_id: str | None = None) -> Path:
    return user_root_dir(data_dir, user_id) / "courses"


def user_scope_dir(
    data_dir: Path,
    scope_kind: str,
    scope_id: str,
    user_id: str | None = None,
) -> Path:
    validate_scope_id(scope_id)
    if scope_kind == "class":
        return user_classes_dir(data_dir, user_id) / scope_id
    if scope_kind == "course":
        return user_courses_dir(data_dir, user_id) / scope_id
    raise ValueError(f"Unsupported scope kind: {scope_kind!r}")


def validate_scope_id(scope_id: str) -> str:
    if (
        not isinstance(scope_id, str)
        or not scope_id
        or scope_id in {".", ".."}
        or any(char in scope_id for char in ("/", "\\", "\0"))
    ):
        raise ValueError("Invalid scope ID")
    return scope_id


def runtime_shared_dir(data_dir: Path) -> Path:
    path = Path(data_dir) / "runtime"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


__all__ = [
    "get_current_user_id",
    "require_user_id",
    "runtime_shared_dir",
    "user_classes_dir",
    "user_context",
    "user_courses_dir",
    "user_root_dir",
    "user_scope_dir",
    "user_settings_path",
    "validate_scope_id",
    "validate_user_id",
]
