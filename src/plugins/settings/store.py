"""Settings persistence (``settings.json``), per-user routing, and the ``settings`` service.

``SettingsStore`` owns single-file durability: load, atomic save (0600, tmp +
``os.replace``), corrupt-file recovery.  ``UserSettingsStoreRegistry`` routes
operations to ``users/<user_id>/settings.json`` via ``ContextVar`` with a
thread-safe LRU cache.  ``SettingsService`` layers specs, validation, defaults,
secret masking and change notification on top.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from core.context import require_user_id, validate_user_id
from core.settings_spec import SettingsSpec

logger = logging.getLogger("lecture_agent.plugins.settings")

Listener = Callable[[str], None]
SECRET_MASK = "********"


class SettingsStore:
    """Thread-safe JSON file holding configured values."""

    def __init__(
        self, path: str | Path, *, logger_: logging.Logger | None = None
    ) -> None:
        self.path = Path(path)
        self.logger = logger_ or logger
        self._lock = threading.RLock()
        self._values: dict[str, Any] = {}
        self._load()

    def get(self, key: str) -> Any:
        with self._lock:
            return self._values.get(key)

    def has(self, key: str) -> bool:
        with self._lock:
            return key in self._values

    def keys(self) -> list[str]:
        with self._lock:
            return sorted(self._values)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._values)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and self.has(key)

    def __len__(self) -> int:
        with self._lock:
            return len(self._values)

    def set(self, key: str, value: Any) -> Any:
        with self._lock:
            if key in self._values and _values_equal(self._values[key], value):
                return value
            updated = dict(self._values)
            updated[key] = value
            self._write(updated)
            self._values = updated
            return value

    def update(
        self, values: Mapping[str, Any], *, delete_keys: Iterable[str] = ()
    ) -> dict[str, Any]:
        """Persist values and remove selected keys in one atomic write."""
        with self._lock:
            updated = dict(self._values)
            updated.update(values)
            for key in delete_keys:
                updated.pop(key, None)
            if _values_equal(updated, self._values):
                return dict(values)
            self._write(updated)
            self._values = updated
            return dict(values)

    def delete(self, key: str) -> bool:
        with self._lock:
            if key not in self._values:
                return False
            updated = dict(self._values)
            updated.pop(key, None)
            self._write(updated)
            self._values = updated
            return True

    def _load(self) -> None:
        if not self.path.exists():
            self._values = {}
            return
        try:
            text = self.path.read_text(encoding="utf-8")
            data = json.loads(text) if text.strip() else {}
            if not isinstance(data, dict):
                raise TypeError("settings.json must contain a JSON object")
        except Exception as exc:  # noqa: BLE001
            backup = self._backup_corrupt()
            self.logger.warning(
                "settings file %s is unreadable (%s); using defaults (backup: %s)",
                self.path,
                exc,
                backup,
            )
            self._values = {}
            return
        self._values = dict(data)

    def _backup_corrupt(self) -> Path | None:
        stem = self.path.name
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for attempt in range(100):
            suffix = "" if attempt == 0 else f"-{attempt}"
            candidate = self.path.with_name(f"{stem}.corrupt-{stamp}{suffix}.bak")
            if candidate.exists():
                continue
            try:
                shutil.copy2(self.path, candidate)
                try:
                    os.chmod(candidate, 0o600)
                except OSError:
                    pass
                return candidate
            except OSError:
                self.logger.exception("failed to back up corrupt settings file")
                return None
        return None

    def _write(self, values: Mapping[str, Any]) -> None:
        """Atomically replace the settings file with 0600 permissions."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(values), ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=f".{self.path.name}.", suffix=".tmp"
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise


class UserSettingsStoreRegistry:
    """Thread-safe LRU registry routing settings operations to ``users/<uid>/settings.json``."""

    def __init__(
        self,
        users_dir: str | Path,
        *,
        max_cached: int = 128,
        logger_: logging.Logger | None = None,
    ) -> None:
        self.users_dir = Path(users_dir)
        self.max_cached = max(4, int(max_cached))
        self.logger = logger_ or logger
        self._lock = threading.RLock()
        self._stores: collections.OrderedDict[str, SettingsStore] = (
            collections.OrderedDict()
        )

    def store_for(self, user_id: str | None = None) -> SettingsStore:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        with self._lock:
            store = self._stores.get(uid)
            if store is not None:
                self._stores.move_to_end(uid)
                return store
            store = SettingsStore(
                self.users_dir / uid / "settings.json", logger_=self.logger
            )
            self._stores[uid] = store
            while len(self._stores) > self.max_cached:
                self._stores.popitem(last=False)
            return store

    @property
    def path(self) -> Path:
        return self.store_for().path

    def get(self, key: str) -> Any:
        return self.store_for().get(key)

    def has(self, key: str) -> bool:
        return self.store_for().has(key)

    def keys(self) -> list[str]:
        return self.store_for().keys()

    def to_dict(self) -> dict[str, Any]:
        return self.store_for().to_dict()

    def __contains__(self, key: object) -> bool:
        return key in self.store_for()

    def __len__(self) -> int:
        return len(self.store_for())

    def set(self, key: str, value: Any) -> Any:
        return self.store_for().set(key, value)

    def update(
        self, values: Mapping[str, Any], *, delete_keys: Iterable[str] = ()
    ) -> dict[str, Any]:
        return self.store_for().update(values, delete_keys=delete_keys)

    def delete(self, key: str) -> bool:
        return self.store_for().delete(key)

    def list_user_ids(self) -> list[str]:
        ids: set[str] = set()
        with self._lock:
            ids.update(self._stores.keys())
        if self.users_dir.is_dir():
            for child in self.users_dir.iterdir():
                if child.is_dir() and (child / "settings.json").is_file():
                    try:
                        ids.add(validate_user_id(child.name))
                    except ValueError:
                        continue
        return sorted(ids)


class SettingsService:
    """Spec registry + typed access to :class:`SettingsStore` or :class:`UserSettingsStoreRegistry`."""

    def __init__(
        self,
        store: SettingsStore | UserSettingsStoreRegistry,
        *,
        emit: Callable[..., Any] | None = None,
        logger_: logging.Logger | None = None,
        seed_env: bool = True,
    ) -> None:
        self._store = store
        self._emit = emit
        self._logger = logger_ or logger
        self._seed_env = seed_env
        self._specs: dict[str, SettingsSpec] = {}
        self._owners: dict[str, str] = {}
        self._listeners: list[Listener] = []
        self._lock = threading.RLock()
        self._sections: dict[str, tuple[str, Callable[[], list[dict[str, Any]]]]] = {}

    def store_for(self, user_id: str | None = None) -> SettingsStore:
        if isinstance(self._store, UserSettingsStoreRegistry):
            return self._store.store_for(user_id)
        return self._store

    def specs(self) -> list[SettingsSpec]:
        with self._lock:
            return sorted(self._specs.values(), key=lambda s: (s.group, s.order, s.key))

    def schema(self) -> list[dict[str, Any]]:
        return [
            {
                "key": spec.key,
                "label": spec.label,
                "type": spec.type.value,
                "default": spec.default,
                "nullable": spec.nullable,
                "group": spec.group,
                "section": spec.section,
                "description": spec.description,
                "options": [
                    {"value": value, "label": label}
                    for value, label in spec.option_pairs()
                ],
                "order": spec.order,
                "placeholder": spec.placeholder,
                "hidden": spec.hidden,
                "readonly": spec.readonly,
                "secret": spec.secret,
                "visible_when": (
                    {"key": spec.visible_when[0], "values": list(spec.visible_when[1])}
                    if spec.visible_when is not None
                    else None
                ),
            }
            for spec in self.specs()
        ]

    def update_values(self, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.set_many(values)

    def get_spec(self, key: str) -> SettingsSpec | None:
        with self._lock:
            return self._specs.get(key)

    def _all_keys(self) -> list[str]:
        with self._lock:
            declared = list(self._specs)
        return list(dict.fromkeys([*sorted(declared), *self._store.keys()]))

    def register_section(
        self, section_id: str, title: str, render: Callable[[], list[dict[str, Any]]]
    ) -> None:
        with self._lock:
            self._sections[section_id] = (title, render)
        self._notify(f"section:{section_id}")

    def unregister_section(self, section_id: str) -> None:
        with self._lock:
            self._sections.pop(section_id, None)
        self._notify(f"section:{section_id}")

    def sections(self) -> list[tuple[str, Callable[[], list[dict[str, Any]]]]]:
        with self._lock:
            return list(self._sections.values())

    def _add_listener(self, listener: Listener) -> Listener:
        with self._lock:
            self._listeners.append(listener)
        return listener

    def _remove_listener(self, listener: Listener) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def _notify(self, reason: str) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(reason)
            except Exception:
                self._logger.exception("settings listener failed: %s", reason)

    def _emit_changed(self, key: str, old: Any, new: Any) -> None:
        if self._emit is None:
            return
        try:
            self._emit("settings.changed", key=key, old=old, new=new)
        except Exception:
            self._logger.exception("failed to emit %s", "settings.changed")

    def register(self, spec: SettingsSpec, *, plugin_id: str = "") -> SettingsSpec:
        if not isinstance(spec, SettingsSpec):
            raise TypeError("register() expects a SettingsSpec")
        with self._lock:
            self._specs[spec.key] = spec
            if plugin_id:
                self._owners[spec.key] = plugin_id
        # Seed environment-backed settings only for single-file stores (not shared multi-user registries,
        # where per-user secrets like CANVAS_TOKEN must never leak across accounts).
        if (
            self._seed_env
            and not isinstance(self._store, UserSettingsStoreRegistry)
            and spec.env
            and not self._store.has(spec.key)
        ):
            for env_name in spec.env:
                raw = os.environ.get(env_name)
                if raw in (None, ""):
                    continue
                try:
                    value = spec.coerce(raw)
                    if not _values_equal(value, spec.default):
                        self._store.set(spec.key, value)
                except (TypeError, ValueError):
                    self._logger.warning(
                        "ignoring invalid %s value from environment", spec.key
                    )
                break
        self._notify(f"register:{spec.key}")
        return spec

    def unregister(
        self,
        key: str | Iterable[str] | None = None,
        *,
        plugin_id: str = "",
    ) -> list[str]:
        wanted: set[str] = set()
        if isinstance(key, str):
            wanted.add(key)
        elif key is not None:
            wanted.update(str(item) for item in key)

        removed: list[str] = []
        with self._lock:
            targets = set(wanted)
            if plugin_id:
                prefix = f"{plugin_id}."
                for existing in self._specs:
                    if (
                        self._owners.get(existing) == plugin_id
                        or existing not in self._owners
                        and existing.startswith(prefix)
                    ):
                        targets.add(existing)
            for existing in sorted(targets):
                if self._specs.pop(existing, None) is not None:
                    self._owners.pop(existing, None)
                    removed.append(existing)
        if removed:
            self._notify("unregister:" + ",".join(removed))
        return removed

    def get(self, key: str, *, user_id: str | None = None) -> Any:
        store = self.store_for(user_id) if user_id is not None else self._store
        if store.has(key):
            return store.get(key)
        spec = self.get_spec(key)
        return spec.default if spec is not None else None

    def _public_value(self, key: str) -> Any:
        val = self.get(key)
        spec = self.get_spec(key)
        if spec is not None and spec.secret:
            return SECRET_MASK if val not in (None, "") else ""
        return val

    def set(self, key: str, value: Any) -> Any:
        return self.set_many({key: value})[key]

    def set_many(self, values: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(values, Mapping):
            raise TypeError("set_many() expects a mapping")
        pending: dict[str, Any] = {}
        old_values: dict[str, Any] = {}
        with self._lock:
            specs = dict(self._specs)
        for key, value in values.items():
            spec = specs.get(key)
            current_val = self.get(key)
            if (
                spec is not None
                and spec.secret
                and value == SECRET_MASK
                and current_val not in (None, "")
            ):
                continue
            pending[key] = (
                spec.coerce(value) if spec is not None else _ensure_jsonable(key, value)
            )
            old_values[key] = current_val
        if not pending:
            return {}
        defaults = {
            key
            for key, value in pending.items()
            if key in specs and _values_equal(value, specs[key].default)
        }
        self._store.update(
            {key: value for key, value in pending.items() if key not in defaults},
            delete_keys=defaults,
        )
        for key, new in pending.items():
            old = old_values[key]
            if not _values_equal(old, new):
                self._emit_changed(key, old, new)
            self._notify(f"set:{key}")
        return dict(pending)

    def reset(self, key: str) -> Any:
        old = self.get(key)
        existed = self._store.delete(key)
        new = self.get(key)
        if existed or old != new:
            self._emit_changed(key, old, new)
            self._notify(f"reset:{key}")
        return new

    def all(self, *, public: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in self._all_keys():
            out[key] = self._public_value(key) if public else self.get(key)
        return out

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "key": spec.key,
                "label": spec.label,
                "type": spec.type.value,
                "group": spec.group,
                "description": spec.description,
                "options": list(spec.options),
                "order": spec.order,
                "placeholder": spec.placeholder,
                "value": self._public_value(spec.key),
                "is_set": self.get(spec.key) not in (None, ""),
            }
            for spec in self.specs()
        ]


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _values_equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _values_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def _ensure_jsonable(key: str, value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"设置项 {key!r} 的值无法序列化为 JSON：{value!r}") from exc


__all__ = [
    "SECRET_MASK",
    "SettingsService",
    "SettingsStore",
    "UserSettingsStoreRegistry",
]
