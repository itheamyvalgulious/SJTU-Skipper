"""Settings persistence (``settings.json``) and the ``settings`` service.

``SettingsStore`` owns durability only: load, atomic save (0600, tmp +
``os.replace``), corrupt-file recovery.  ``SettingsService`` layers specs,
validation, defaults, secret masking and change notification on top.
"""

from __future__ import annotations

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

from core.settings_spec import SettingsSpec

logger = logging.getLogger("lecture_agent.plugins.settings")

Listener = Callable[[str], None]


class SettingsStore:
    """Thread-safe JSON file holding configured values.

    Defaults are *not* written to disk until a value is actually set.  A
    corrupt file is moved aside (best effort) and the store falls back to an
    empty mapping so a bad byte never blocks startup.
    """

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
        except Exception as exc:  # noqa: BLE001 - any damage falls back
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
        """Move the damaged file aside; never raise."""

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
                except OSError:  # pragma: no cover - exotic filesystems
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


class SettingsService:
    """Spec registry + typed access to :class:`SettingsStore`.

    Other plugins access settings through this service. Accepted changes emit
    ``settings.changed`` with the key and its previous and current values.
    """

    def __init__(
        self,
        store: SettingsStore,
        *,
        emit: Callable[..., Any] | None = None,
        logger_: logging.Logger | None = None,
    ) -> None:
        self._store = store
        self._emit = emit
        self._logger = logger_ or logger
        self._specs: dict[str, SettingsSpec] = {}
        # key -> owning plugin id, so a hot-unplugged plugin can drop its specs.
        self._owners: dict[str, str] = {}
        self._listeners: list[Listener] = []
        self._lock = threading.RLock()
        self._sections: dict[str, tuple[str, Callable[[], list[dict[str, Any]]]]] = {}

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
        """Every declared or stored key (internal: ``all`` uses it)."""

        with self._lock:
            declared = list(self._specs)
        return list(dict.fromkeys([*sorted(declared), *self._store.keys()]))

    def register_section(
        self, section_id: str, title: str, render: Callable[[], list[dict[str, Any]]]
    ) -> None:
        """Register a settings section whose service owns its persistence."""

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
        """Declare a setting (idempotent per key) and return the spec.

        ``plugin_id`` records the owner so :meth:`unregister` can drop every
        spec of a plugin that is unloaded at runtime.
        """

        if not isinstance(spec, SettingsSpec):
            raise TypeError("register() expects a SettingsSpec")
        with self._lock:
            self._specs[spec.key] = spec
            if plugin_id:
                self._owners[spec.key] = plugin_id
        # Seed explicitly declared environment-backed settings into the store
        # once.  This keeps the settings page truthful: what the UI shows is
        # exactly what the plugins read.
        if spec.env and not self._store.has(spec.key):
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
        """Drop declared specs by key(s) or by owning plugin.

        With ``plugin_id``, remove its owned specs and unowned specs with the
        ``"<plugin_id>."`` prefix. ``key`` can select one or more keys.
        Return the removed keys.
        """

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

    def get(self, key: str) -> Any:
        """Return the stored value, the declared default, or ``None``."""

        if self._store.has(key):
            return self._store.get(key)
        spec = self.get_spec(key)
        return spec.default if spec is not None else None

    def _public_value(self, key: str) -> Any:
        return self.get(key)

    def set(self, key: str, value: Any) -> Any:
        """Validate and save one effective value."""

        return self.set_many({key: value})[key]

    def set_many(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Validate every value, then persist all values in one write."""

        if not isinstance(values, Mapping):
            raise TypeError("set_many() expects a mapping")
        pending: dict[str, Any] = {}
        old_values: dict[str, Any] = {}
        with self._lock:
            specs = dict(self._specs)
        for key, value in values.items():
            spec = specs.get(key)
            pending[key] = (
                spec.coerce(value) if spec is not None else _ensure_jsonable(key, value)
            )
            old_values[key] = self.get(key)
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
        return pending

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
                "value": (value := self.get(spec.key)),
                "is_set": value not in (None, ""),
            }
            for spec in self.specs()
        ]


def _values_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without treating booleans as numbers."""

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
    """Store undeclared settings only when they survive a JSON round trip."""

    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"设置项 {key!r} 的值无法序列化为 JSON：{value!r}") from exc


__all__ = ["SettingsService", "SettingsStore"]
