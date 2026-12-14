"""Multiplex requests over the private Bun process pipes with shared 0700 runtime storage and BYOK namespace merging."""

from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable, Collection, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from core.agent_types import IPCMethod, RuntimeFrameType
from core.byok import (
    assert_provider_id_allowed,
    assert_selector_allowed,
    is_multi_user_uid,
    namespace_provider_id,
    parse_namespaced_provider,
    resolve_user_role_selector,
    rewrite_selector_to_namespaced,
    validate_byok_provider_definition,
)
from core.context import (
    DEFAULT_USER_ID,
    get_current_user_id,
    runtime_shared_dir,
    user_context,
    user_settings_path,
)

logger = logging.getLogger(__name__)

_DEFAULT_PLATFORM_MODELS: dict[str, Any] = {
    "providers": {
        "deepseek": {
            "baseUrl": "https://api.deepseek.com",
            "api": "openai-completions",
            "auth": "apiKey",
            "models": [
                {
                    "id": "deepseek-flash",
                    "input": ["text", "image"],
                    "reasoning": True,
                    "contextWindow": 1000000,
                    "maxTokens": 384000,
                }
            ],
        }
    }
}
_DEFAULT_PLATFORM_ROLES: dict[str, str] = {"default": "deepseek/deepseek-flash:high"}


class RuntimeClient:
    def __init__(
        self,
        data_dir: Path,
        *,
        settings=None,
        telemetry=None,
        platform_llm: Mapping[str, Any] | None = None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self._settings = settings
        self._telemetry = telemetry
        self._platform_llm_config: dict[str, Any] = (
            deepcopy(dict(platform_llm)) if isinstance(platform_llm, Mapping) else {}
        )
        self._shared_dir: Path | None = None
        self._reader: threading.Thread | None = None
        self._process = None
        self._lock = threading.RLock()
        self._byok_lock = threading.RLock()
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict[str, queue.Queue] = {}
        self._pending_users: dict[str, str] = {}
        self._last_user_id: str | None = None
        self._suppress_settings_persist = False
        self._reader_error: str | None = None
        self._closed = False
        self._callback_handler: Callable[[dict[str, Any]], Any] | None = None
        self._roles_lock = threading.RLock()
        self._roles_sync_lock = threading.Lock()
        self._roles = {
            "default": {"id": "default", "title": "默认", "input": ["text"]},
            "compaction": {
                "id": "compaction",
                "title": "上下文压缩",
                "input": ["text"],
            },
        }
        self._role_owners: dict[str, str] = {}
        self._saved_role_selectors_by_user: dict[str, dict[str, str]] = {}
        self._deferred_role_selectors: dict[str, str] = {}
        self._registry_persistence = False
        self._roles_ready = threading.Event()
        self._roles_ready.set()

    @property
    def _saved_role_selectors(self) -> dict[str, str]:
        return self._load_role_selectors()

    @_saved_role_selectors.setter
    def _saved_role_selectors(self, value: dict[str, str] | None) -> None:
        uid = get_current_user_id() or DEFAULT_USER_ID
        if value is None:
            self._saved_role_selectors_by_user.pop(uid, None)
        else:
            self._saved_role_selectors_by_user[uid] = dict(value)

    def _load_role_selectors(self) -> dict[str, str]:
        uid = get_current_user_id() or DEFAULT_USER_ID
        if uid not in self._saved_role_selectors_by_user:
            settings = self._settings or self._settings_store(uid)
            with user_context(uid):
                self._saved_role_selectors_by_user[uid] = dict(
                    settings.get("llm.roles") or {}
                )
        return self._saved_role_selectors_by_user[uid]

    @staticmethod
    def _selector_alias(pattern: str) -> tuple[str | None, str]:
        pattern = pattern.strip()
        target, separator, level = pattern.rpartition(":")
        suffix = ""
        if separator and level in (
            "off",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
            "auto",
        ):
            pattern = target
            suffix = f":{level}"
        if pattern == "*":
            return "default", suffix
        if pattern.startswith("@"):
            return pattern[1:], suffix
        if pattern.startswith("pi/"):
            return pattern[3:], suffix
        return None, suffix

    def _default_selector(self, saved: dict[str, str]) -> str:
        def expand(role: str, seen: set[str]) -> str:
            if role in seen or role not in saved:
                raise ValueError("Default role has no model selector")
            patterns = []
            for pattern in saved[role].split(","):
                target, suffix = self._selector_alias(pattern)
                value = (
                    expand(target, seen | {role})
                    if target is not None
                    else pattern.strip()
                )
                if target is not None and suffix:
                    candidates = []
                    for item in value.split(","):
                        _, previous_suffix = self._selector_alias(item)
                        candidates.append(item.removesuffix(previous_suffix) + suffix)
                    value = ",".join(candidates)
                patterns.append(value)
            return ",".join(patterns)

        return expand("default", set())

    def _affected_roles(
        self, selectors: dict[str, str], removed: Collection[str] | None = None
    ) -> set[str]:
        # Follow aliases back from missing roles at startup or from an unloaded owner.
        dependents: dict[str, list[str]] = {}
        affected = set(removed or ())
        for role, selector in selectors.items():
            for part in selector.split(","):
                target, _ = self._selector_alias(part)
                if target is None:
                    continue
                dependents.setdefault(target, []).append(role)
                if removed is None and target not in self._roles:
                    affected.add(role)
        pending = list(affected)
        while pending:
            for role in dependents.get(pending.pop(), ()):
                if role not in affected:
                    affected.add(role)
                    pending.append(role)
        return affected

    @staticmethod
    def _registered_selectors(
        roles: Collection[dict[str, Any]], saved: Mapping[str, str]
    ) -> dict[str, str]:
        return {
            role["id"]: saved.get(role["id"], role.get("default_selector", "@default"))
            for role in roles
        }

    def _role_selectors(self, saved: dict[str, str]) -> dict[str, str]:
        selectors = self._registered_selectors(self._roles.values(), saved)
        self._deferred_role_selectors = {}
        for role in self._affected_roles(selectors):
            replacement = (
                self._default_selector(saved) if role == "default" else "@default"
            )
            selectors[role] = replacement
            self._deferred_role_selectors[role] = replacement
        return selectors

    def list_roles(self) -> list[dict[str, Any]]:
        with self._roles_lock:
            return [
                dict(role, input=list(role["input"])) for role in self._roles.values()
            ]

    def _sync_roles(self) -> None:
        with self._lock:
            running = (
                not self._closed
                and self._process is not None
                and self._process.poll() is None
            )
        if not running:
            return
        self._roles_ready.wait()
        if self._reader_error is not None:
            raise RuntimeError(self._reader_error)
        with self._roles_lock:
            selectors = self._role_selectors(
                self._load_role_selectors() or _DEFAULT_PLATFORM_ROLES
            )
            roles = self.list_roles()
            self._registry_persistence = True
        try:
            self._raw_call(IPCMethod.ROLES_SYNC, roles=roles, selectors=selectors)
        finally:
            with self._roles_lock:
                self._registry_persistence = False

    def register_role(
        self,
        owner: str,
        role: str,
        title: str,
        *,
        input: tuple[str, ...] = ("text",),
        default_selector: str | None = None,
    ) -> None:
        if default_selector is not None and not default_selector.strip():
            raise ValueError("Role default selector must not be blank")
        for name, value in (("owner", owner), ("role", role), ("title", title)):
            if not value.strip() or value != value.strip():
                raise ValueError(f"Role {name} must be a nonempty trimmed string")
        if (
            not input
            or any(value not in ("text", "image") for value in input)
            or len(set(input)) != len(input)
        ):
            raise ValueError("Role input must contain unique text or image formats")
        with self._roles_sync_lock, user_context(DEFAULT_USER_ID):
            if self._closed:
                raise RuntimeError("Agent runtime is closed")
            with self._roles_lock:
                if role in self._roles:
                    raise ValueError(f"Role {role!r} is already registered")
                self._load_role_selectors()
                self._roles[role] = {"id": role, "title": title, "input": list(input)}
                if default_selector is not None:
                    self._roles[role]["default_selector"] = default_selector
                self._role_owners[role] = owner
            try:
                self._sync_roles()
            except Exception:
                with self._roles_lock:
                    del self._roles[role]
                    del self._role_owners[role]
                raise

    def unregister_roles(self, owner: str) -> None:
        with self._roles_sync_lock, user_context(DEFAULT_USER_ID):
            with self._roles_lock:
                removed = {
                    role: self._roles[role]
                    for role, registered_owner in self._role_owners.items()
                    if registered_owner == owner
                }
                if not removed:
                    return
                saved = self._load_role_selectors()
                previous = {role: saved[role] for role in removed if role in saved}
                affected = self._affected_roles(saved, removed)
                default_selector = (
                    self._default_selector(saved) if "default" in affected else None
                )
                for role in removed:
                    del self._roles[role]
                    del self._role_owners[role]
                    saved.pop(role, None)
                changed = {
                    role: selector
                    for role, selector in saved.items()
                    if role in affected
                }
                for role in changed:
                    saved[role] = default_selector if role == "default" else "@default"
            try:
                self._sync_roles()
            except Exception:
                with self._roles_lock:
                    self._roles.update(removed)
                    self._role_owners.update({role: owner for role in removed})
                    saved.update(previous)
                    saved.update(changed)
                raise

    @property
    def runtime_dir(self) -> Path:
        if self._shared_dir is None:
            raise RuntimeError("Agent runtime has not started")
        return self._shared_dir

    def _ensure_shared_dir(self) -> Path:
        shared = runtime_shared_dir(self.data_dir)
        shared.chmod(0o700)
        return shared

    def _auth_json_path(self) -> Path:
        return self._ensure_shared_dir() / "auth.json"

    def _platform_llm_path(self) -> Path:
        return self._ensure_shared_dir() / "platform_llm.json"

    def _load_saved_credentials(self) -> dict[str, Any]:
        path = self._auth_json_path()
        if path.is_file():
            try:
                return dict(
                    (json.loads(path.read_text("utf-8")) or {}).get("llm") or {}
                )
            except (OSError, ValueError):
                return {}
        return {}

    def _build_platform_llm_from_config(
        self, cfg: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, str], str]:
        pid = str(cfg.get("provider_id") or "platform").strip() or "platform"
        base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
        api = (
            str(cfg.get("api") or "openai-completions").strip() or "openai-completions"
        )
        api_key = str(cfg.get("api_key") or "").strip()
        raw_models = cfg.get("models")
        models_list = deepcopy(list(raw_models)) if isinstance(raw_models, list) else []
        raw_roles = cfg.get("roles")
        roles = (
            {
                str(k): str(v)
                for k, v in raw_roles.items()
                if str(k).strip() and str(v).strip()
            }
            if isinstance(raw_roles, Mapping)
            else {}
        )
        if base_url and models_list:
            models = {
                "providers": {
                    pid: {
                        "baseUrl": base_url,
                        "api": api,
                        "auth": "apiKey",
                        "models": models_list,
                    }
                }
            }
            if "default" not in roles:
                first_id = str(models_list[0].get("id") or "").strip()
                if first_id:
                    roles["default"] = f"{pid}/{first_id}"
            return models, (roles or dict(_DEFAULT_PLATFORM_ROLES)), api_key
        return {}, {}, api_key

    def _load_platform_llm_record(self) -> dict[str, Any]:
        pfile = self._platform_llm_path()
        if pfile.is_file():
            try:
                raw = json.loads(pfile.read_text("utf-8"))
                models = raw.get("models")
                roles = raw.get("roles")
                if isinstance(models, dict) and isinstance(
                    models.get("providers"), dict
                ):
                    return {
                        "provider_id": str(raw.get("provider_id") or "").strip(),
                        "api_key": str(raw.get("api_key") or "").strip(),
                        "models": deepcopy(models),
                        "roles": dict(roles or _DEFAULT_PLATFORM_ROLES),
                    }
            except (OSError, ValueError):
                pass
        if self._platform_llm_config:
            models, roles, api_key = self._build_platform_llm_from_config(
                self._platform_llm_config
            )
            if models:
                return {
                    "provider_id": str(
                        self._platform_llm_config.get("provider_id") or "platform"
                    ).strip()
                    or "platform",
                    "api_key": api_key,
                    "models": models,
                    "roles": roles,
                }
        return {
            "provider_id": "deepseek",
            "api_key": "",
            "models": deepcopy(_DEFAULT_PLATFORM_MODELS),
            "roles": dict(_DEFAULT_PLATFORM_ROLES),
        }

    def _load_platform_llm(self) -> tuple[dict[str, Any], dict[str, str]]:
        rec = self._load_platform_llm_record()
        return deepcopy(rec["models"]), dict(rec["roles"])

    def _save_platform_llm(
        self,
        models: Mapping[str, Any],
        roles: Mapping[str, str],
        *,
        provider_id: str | None = None,
        api_key: str | None = None,
    ) -> None:
        pfile = self._platform_llm_path()
        prev_key = ""
        prev_pid = ""
        if pfile.is_file():
            try:
                old = json.loads(pfile.read_text("utf-8"))
                prev_key = str(old.get("api_key") or "").strip()
                prev_pid = str(old.get("provider_id") or "").strip()
            except (OSError, ValueError):
                pass
        elif self._platform_llm_config:
            prev_key = str(self._platform_llm_config.get("api_key") or "").strip()
            prev_pid = str(self._platform_llm_config.get("provider_id") or "").strip()
        providers = dict(models.get("providers") or {})
        resolved_pid = (
            (provider_id or "").strip() or prev_pid or next(iter(providers), "platform")
        )
        resolved_key = prev_key if api_key is None else str(api_key).strip()
        pfile.write_text(
            json.dumps(
                {
                    "provider_id": resolved_pid,
                    "api_key": resolved_key,
                    "models": dict(models),
                    "roles": dict(roles),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        pfile.chmod(0o600)

    def get_platform_llm(self) -> dict[str, Any]:
        rec = self._load_platform_llm_record()
        providers = dict((rec["models"] or {}).get("providers") or {})
        pid = rec.get("provider_id") or next(iter(providers), "platform")
        pdef = dict(providers.get(pid) or {})
        creds = self._load_saved_credentials()
        has_cred = bool(rec.get("api_key")) or bool(
            isinstance(creds.get(pid), Mapping)
            and str(creds[pid].get("key") or "").strip()
        )
        return {
            "provider_id": pid,
            "base_url": str(pdef.get("baseUrl") or ""),
            "api": str(pdef.get("api") or "openai-completions"),
            "api_key_configured": has_cred,
            "models": deepcopy(rec["models"]),
            "roles": dict(rec["roles"]),
        }

    def update_platform_llm(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        rec = self._load_platform_llm_record()
        providers = deepcopy(dict((rec["models"] or {}).get("providers") or {}))
        pid = (
            str(
                payload.get("provider_id") or rec.get("provider_id") or "platform"
            ).strip()
            or "platform"
        )
        current_pdef = dict(providers.get(pid) or {})
        raw_models = payload.get("models")
        if isinstance(raw_models, Mapping) and isinstance(
            raw_models.get("providers"), Mapping
        ):
            next_models = deepcopy(dict(raw_models))
        else:
            next_pdef = {
                **current_pdef,
                "baseUrl": str(
                    payload.get("base_url") or current_pdef.get("baseUrl") or ""
                )
                .strip()
                .rstrip("/"),
                "api": str(
                    payload.get("api")
                    or current_pdef.get("api")
                    or "openai-completions"
                ).strip(),
                "auth": str(current_pdef.get("auth") or "apiKey"),
                "models": deepcopy(
                    list(payload.get("provider_models"))
                    if isinstance(payload.get("provider_models"), list)
                    else list(current_pdef.get("models") or [])
                ),
            }
            if not next_pdef["baseUrl"]:
                raise ValueError("base_url 不能为空")
            if not next_pdef["models"]:
                raise ValueError("至少需要配置一个模型")
            providers[pid] = next_pdef
            next_models = {"providers": providers}
        raw_roles = payload.get("roles")
        next_roles = (
            {
                str(k): str(v)
                for k, v in raw_roles.items()
                if str(k).strip() and str(v).strip()
            }
            if isinstance(raw_roles, Mapping)
            else dict(rec["roles"])
        )
        raw_key = payload.get("api_key")
        next_key: str | None = (
            str(raw_key).strip()
            if isinstance(raw_key, str) and raw_key.strip()
            else None
        )
        self._save_platform_llm(
            next_models,
            next_roles,
            provider_id=pid,
            api_key=next_key,
        )
        with self._byok_lock:
            merged = self._collect_all_multi_user_providers(next_models)
            prev_suppress = self._suppress_settings_persist
            self._suppress_settings_persist = True
            try:
                if next_key is not None:
                    self._raw_call(IPCMethod.CREDENTIALS, provider=pid, key=next_key)
                self._raw_call(IPCMethod.CONFIGURE, models=merged, roles=next_roles)
            finally:
                self._suppress_settings_persist = prev_suppress
        return self.get_platform_llm()

    def _settings_store(self, uid: str | None = None):
        from plugins.settings.store import SettingsStore

        return SettingsStore(user_settings_path(self.data_dir, uid))

    def _read_user_llm(
        self, uid: str
    ) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
        if self._settings is not None:
            with user_context(uid):
                m = self._settings.get("llm.models")
                r = self._settings.get("llm.roles")
        else:
            store = self._settings_store(uid)
            m = store.get("llm.models")
            r = store.get("llm.roles")
        return (
            deepcopy(dict(m)) if isinstance(m, Mapping) else None,
            dict(r) if isinstance(r, Mapping) else None,
        )

    def _write_user_llm(
        self, uid: str, models: Mapping[str, Any], roles: Mapping[str, str]
    ) -> None:
        payload = {"llm.models": deepcopy(dict(models)), "llm.roles": dict(roles)}
        if self._settings is not None:
            with user_context(uid):
                self._settings.set_many(payload)
        else:
            self._settings_store(uid).update(payload)
        self._saved_role_selectors_by_user[uid] = dict(roles)

    def _collect_all_multi_user_providers(
        self,
        platform_models: Mapping[str, Any],
        *,
        override_uid: str | None = None,
        override_user_models: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_providers: dict[str, Any] = deepcopy(
            dict(platform_models.get("providers") or {})
        )
        saved_creds = self._load_saved_credentials()
        users_root = self.data_dir / "users"
        uids: set[str] = set()
        if users_root.is_dir():
            for child in users_root.iterdir():
                if child.is_dir() and is_multi_user_uid(child.name):
                    uids.add(child.name)
        if override_uid and is_multi_user_uid(override_uid):
            uids.add(override_uid)
        for cred_key in saved_creds:
            parsed = parse_namespaced_provider(cred_key)
            if parsed is not None and is_multi_user_uid(parsed[0]):
                uids.add(parsed[0])

        for uid in sorted(uids):
            if uid == override_uid and override_user_models is not None:
                u_models: Mapping[str, Any] | None = override_user_models
            else:
                u_models, _ = self._read_user_llm(uid)
            if isinstance(u_models, Mapping) and isinstance(
                u_models.get("providers"), Mapping
            ):
                for pid, pdef in u_models["providers"].items():
                    if not isinstance(pdef, Mapping):
                        continue
                    ns_id = namespace_provider_id(uid, str(pid))
                    merged_providers[ns_id] = deepcopy(dict(pdef))

            # Also materialize any platform apiKey template for which user saved a BYOK credential
            for cred_key in saved_creds:
                parsed = parse_namespaced_provider(cred_key)
                if parsed is not None and parsed[0] == uid:
                    ns_id = namespace_provider_id(uid, parsed[1])
                    if ns_id not in merged_providers and parsed[
                        1
                    ] in platform_models.get("providers", {}):
                        merged_providers[ns_id] = deepcopy(
                            dict(platform_models["providers"][parsed[1]])
                        )

        merged_cfg = deepcopy(dict(platform_models))
        merged_cfg["providers"] = merged_providers
        return merged_cfg

    def _bootstrap(self):
        rec = self._load_platform_llm_record()
        platform_models = deepcopy(rec["models"])
        platform_roles = dict(rec["roles"])
        merged_models = self._collect_all_multi_user_providers(platform_models)
        creds = self._load_saved_credentials()
        if rec.get("api_key") and rec.get("provider_id"):
            creds[str(rec["provider_id"])] = {
                "type": "api_key",
                "key": str(rec["api_key"]),
            }
        with self._roles_lock, user_context(DEFAULT_USER_ID):
            saved = self._load_role_selectors()
            bootstrap: dict[str, Any] = {
                "credentials": creds,
                "registered_roles": self.list_roles(),
            }
            effective_roles = {**platform_roles, **saved}
            selectors = self._role_selectors(effective_roles)
            if (
                saved
                or platform_roles != _DEFAULT_PLATFORM_ROLES
                or self._deferred_role_selectors
            ):
                self._saved_role_selectors_by_user[DEFAULT_USER_ID] = effective_roles
                bootstrap["roles"] = {**effective_roles, **selectors}
            self._registry_persistence = True
        if merged_models.get("providers"):
            bootstrap["models"] = merged_models
        if self._telemetry is not None:
            bootstrap["telemetry"] = self._telemetry.config().to_runtime_dict()
        return bootstrap

    def configure_telemetry(self, config: dict[str, Any]) -> None:
        if (
            self._process is not None
            and self._process.poll() is None
            and not self._closed
        ):
            self._raw_call(IPCMethod.TELEMETRY_CONFIGURE, **config)

    def _persist(self, message):
        if "settings" in message and not self._suppress_settings_persist:
            uid = get_current_user_id() or DEFAULT_USER_ID
            if not is_multi_user_uid(uid):
                if "roles" in message["settings"]:
                    with self._roles_lock:
                        saved = self._load_role_selectors()
                        for role, selector in message["settings"]["roles"].items():
                            if (
                                self._registry_persistence
                                and self._deferred_role_selectors.get(role) == selector
                            ):
                                continue
                            saved[role] = selector
                            self._deferred_role_selectors.pop(role, None)
                        self._registry_persistence = False
                raw_models = message["settings"].get("models")
                clean_settings = deepcopy(message["settings"])
                if isinstance(raw_models, Mapping) and isinstance(
                    raw_models.get("providers"), Mapping
                ):
                    platform_providers = {
                        k: v
                        for k, v in raw_models["providers"].items()
                        if parse_namespaced_provider(k) is None
                    }
                    clean_settings["models"] = {
                        **dict(raw_models),
                        "providers": platform_providers,
                    }
                    if platform_providers:
                        self._save_platform_llm(
                            clean_settings["models"],
                            clean_settings.get("roles") or _DEFAULT_PLATFORM_ROLES,
                        )
                values = {f"llm.{key}": value for key, value in clean_settings.items()}
                if self._settings is not None:
                    self._settings.set_many(values)
                else:
                    self._settings_store(DEFAULT_USER_ID).update(values)
        if "credentials" in message:
            auth_path = self._auth_json_path()
            descriptor, name = tempfile.mkstemp(
                prefix="auth-", suffix=".tmp", dir=auth_path.parent
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                    json.dump(
                        {"llm": message["credentials"]},
                        output,
                        ensure_ascii=False,
                        indent=2,
                    )
                os.chmod(name, 0o600)
                os.replace(name, auth_path)
            finally:
                Path(name).unlink(missing_ok=True)

    def _start(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Agent runtime is closed")
            if self._process is not None and self._process.poll() is None:
                return
            self.data_dir.mkdir(parents=True, exist_ok=True)
            if self._reader is not None:
                self._reader.join()
            root = self._ensure_shared_dir()
            shutil.rmtree(root / "workspaces", ignore_errors=True)
            for stale in root.glob("models-*.yml"):
                stale.unlink(missing_ok=True)
            bootstrap = root / "bootstrap.json"
            bootstrap.write_text(
                json.dumps(self._bootstrap(), ensure_ascii=False), "utf-8"
            )
            bootstrap.chmod(0o600)
            entry = Path(__file__).with_name("main.ts")
            process = subprocess.Popen(
                ["bun", str(entry), str(root)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
            self._shared_dir = root
            self._process = process
            self._reader_error = None
            self._roles_ready.clear()
            self._reader = threading.Thread(
                target=self._read, args=(process,), daemon=True
            )
            self._reader.start()
            threading.Thread(target=self._logs, args=(process,), daemon=True).start()

    def _logs(self, process):
        for line in process.stderr:
            logging.getLogger("lecture_agent.runtime.bun").info("%s", line.rstrip())

    def set_callback_handler(
        self, handler: Callable[[dict[str, Any]], Any] | None
    ) -> None:
        with self._lock:
            self._callback_handler = handler

    def _callback(self, process, message, handler):
        if self._closed or self._process is not process:
            return
        callback_id = message["id"]
        try:
            request = {
                key: message[key]
                for key in ("session_id", "role", "kind", "name", "arguments")
            }
            if handler is None:
                raise RuntimeError("Agent callback handler is not registered")
            response = json.dumps(
                {"callback_id": callback_id, "result": handler(request)},
                ensure_ascii=False,
            )
        except Exception as exc:
            logger.exception("Agent callback %s failed", callback_id)
            response = json.dumps(
                {"callback_id": callback_id, "error": str(exc) or type(exc).__name__}
            )
        with self._write_lock:
            if (
                self._closed
                or self._process is not process
                or process.poll() is not None
                or self._reader_error is not None
            ):
                return
            try:
                process.stdin.write(response + "\n")
                process.stdin.flush()
            except (OSError, ValueError):
                return

    def _read(self, process):
        try:
            for line in process.stdout:
                message = json.loads(line)
                if message.get("type") == "persistence":
                    req_uid = (
                        self._pending_users.get(str(message.get("id", "")))
                        or self._last_user_id
                    )
                    with user_context(req_uid):
                        self._persist(message)
                    continue
                if message.get("type") == "callback":
                    threading.Thread(
                        target=self._callback,
                        args=(process, message, self._callback_handler),
                        daemon=True,
                    ).start()
                    continue
                message["type"] = RuntimeFrameType(message["type"])
                with self._roles_lock:
                    self._registry_persistence = False
                self._roles_ready.set()
                with self._pending_lock:
                    target = self._pending.get(str(message.get("id", "")))
                if target is not None:
                    target.put(message)
        except Exception as exc:
            logger.exception("Agent runtime reader failed")
            reason = str(exc)
            if process.poll() is None:
                process.kill()
                process.wait()
        else:
            reason = f"Agent runtime exited ({process.wait()})"
        with self._pending_lock:
            if self._process is process:
                self._reader_error = reason
                for target in self._pending.values():
                    target.put({"type": RuntimeFrameType.ERROR, "error": reason})
        self._roles_ready.set()

    def _raw_stream(self, method: IPCMethod, *, on_sent=None, **params):
        with self._lock:
            if method in (IPCMethod.CANCEL, IPCMethod.CLOSE_SESSION, IPCMethod.MESSAGE):
                if (
                    self._closed
                    or self._process is None
                    or self._process.poll() is not None
                ):
                    if method == IPCMethod.MESSAGE:
                        raise RuntimeError("Agent runtime is closed")
                    return
            else:
                self._start()
        request_id = uuid.uuid4().hex
        target: queue.Queue = queue.Queue()
        with self._pending_lock:
            if self._reader_error is not None:
                raise RuntimeError(self._reader_error)
            self._pending[request_id] = target
            cur_uid = get_current_user_id()
            if cur_uid:
                self._pending_users[request_id] = cur_uid
                self._last_user_id = cur_uid
        try:
            with self._write_lock:
                process = self._process
                assert process is not None and process.stdin is not None
                process.stdin.write(
                    json.dumps(
                        {"id": request_id, "method": method, "params": params},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                process.stdin.flush()
            if on_sent is not None:
                on_sent()
            while True:
                message = target.get()
                if message["type"] == RuntimeFrameType.ERROR:
                    raise RuntimeError(message["error"])
                yield message
                if message["type"] == RuntimeFrameType.RESULT:
                    break
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)
                self._pending_users.pop(request_id, None)

    def _raw_call(self, method: IPCMethod, **params) -> dict[str, Any]:
        for message in self._raw_stream(method, **params):
            if message["type"] == RuntimeFrameType.RESULT:
                return message["result"]
        if method in (IPCMethod.CANCEL, IPCMethod.CLOSE_SESSION):
            return {}
        raise RuntimeError("Agent runtime returned no result")

    # --------------------------------------- Multi-user BYOK Namespace Routing

    def _platform_oauth_ids(self, platform_models: Mapping[str, Any]) -> set[str]:
        return {
            pid
            for pid, pdef in (platform_models.get("providers") or {}).items()
            if isinstance(pdef, Mapping) and pdef.get("auth") == "oauth"
        }

    def _effective_user_definitions(
        self, uid: str, raw_catalog: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, str], bool]:
        """Return `(user_models, user_roles, has_custom_models)` for *uid*."""
        u_models, u_roles = self._read_user_llm(uid)
        platform_models, platform_roles = self._load_platform_llm()
        raw_defs = raw_catalog.get("definitions") or {}
        if not platform_models.get("providers") and isinstance(
            raw_defs.get("models"), Mapping
        ):
            unprefixed = {
                k: v
                for k, v in (raw_defs["models"].get("providers") or {}).items()
                if parse_namespaced_provider(k) is None
            }
            if unprefixed:
                platform_models = {"providers": deepcopy(unprefixed)}

        if u_models is not None and isinstance(u_models.get("providers"), Mapping):
            models = deepcopy(u_models)
            has_custom = True
        else:
            models = deepcopy(platform_models)
            has_custom = False

        base_roles = u_roles if u_roles is not None else platform_roles
        selectors = self._registered_selectors(self.list_roles(), base_roles)
        return models, selectors, has_custom

    def _build_user_catalog(self, uid: str) -> dict[str, Any]:
        raw_cat = self._raw_call(IPCMethod.CATALOG)
        models, selectors, has_custom = self._effective_user_definitions(uid, raw_cat)
        raw_providers_by_id = {
            item["id"]: item for item in (raw_cat.get("providers") or ())
        }

        visible_providers: list[dict[str, Any]] = []
        for pid, pdef in (models.get("providers") or {}).items():
            ns_id = namespace_provider_id(uid, pid)
            ns_entry = raw_providers_by_id.get(ns_id)
            plat_entry = raw_providers_by_id.get(pid)
            auth_mode = str(pdef.get("auth") or "apiKey")
            if ns_entry is not None:
                configured = bool(ns_entry.get("configured"))
                source = ns_entry.get("source", "project")
            elif not has_custom and auth_mode == "oauth" and plat_entry is not None:
                configured = bool(plat_entry.get("configured"))
                source = plat_entry.get("source", "project")
            else:
                configured = auth_mode == "none" or bool(pdef.get("apiKey"))
                source = "config" if pdef.get("apiKey") else "project"
            visible_providers.append(
                {
                    "id": pid,
                    "api": str(pdef.get("api") or "openai-completions"),
                    "auth": auth_mode,
                    "baseUrl": str(pdef.get("baseUrl") or ""),
                    "configured": configured,
                    "source": source,
                    "models": deepcopy(list(pdef.get("models") or ())),
                }
            )

        roles_info: dict[str, Any] = {}
        role_errors: dict[str, Any] = {}
        role_defs = self.list_roles()
        avail_map = dict(models.get("providers") or {})
        for rdef in role_defs:
            rid = rdef["id"]
            resolved, err = resolve_user_role_selector(
                uid, rid, selectors, role_defs, avail_map
            )
            if err is not None or resolved is None:
                role_errors[rid] = {
                    "selector": selectors.get(rid, "@default"),
                    "error": err or "Invalid role selector",
                }
            else:
                roles_info[rid] = resolved

        u_models_saved, u_roles_saved = self._read_user_llm(uid)
        defs_roles = (
            dict(u_roles_saved) if u_roles_saved is not None else dict(selectors)
        )
        defs_models = (
            deepcopy(u_models_saved) if u_models_saved is not None else deepcopy(models)
        )
        return {
            "providers": visible_providers,
            "role_definitions": role_defs,
            "definitions": {"models": defs_models, "roles": defs_roles},
            "definition_schema": raw_cat.get("definition_schema", {}),
            "selectors": selectors,
            "roles": roles_info,
            "role_errors": role_errors,
        }

    def _apply_user_configuration(
        self,
        uid: str,
        user_models: Mapping[str, Any],
        user_roles: Mapping[str, str],
        *,
        strict_all_roles: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(user_models, Mapping) or not isinstance(
            user_models.get("providers"), Mapping
        ):
            raise TypeError("Invalid models configuration")
        if not isinstance(user_roles, Mapping):
            raise TypeError("Invalid roles configuration")

        platform_models, platform_roles = self._load_platform_llm()
        oauth_ids = self._platform_oauth_ids(platform_models)

        cleaned_providers: dict[str, Any] = {}
        for raw_pid, pdef in user_models["providers"].items():
            if not isinstance(pdef, Mapping):
                raise TypeError(f"Invalid provider definition: {raw_pid!r}")
            clean_pid = validate_byok_provider_definition(
                uid,
                str(raw_pid),
                pdef,
                platform_oauth_providers=oauth_ids,
                require_models=True,
            )
            for m in pdef.get("models") or ():
                if not isinstance(m, Mapping) or not str(m.get("id") or "").strip():
                    raise ValueError(f"Provider {clean_pid} contains an empty model id")
            cleaned_providers[clean_pid] = deepcopy(dict(pdef))

        cleaned_models = deepcopy(dict(user_models))
        cleaned_models["providers"] = cleaned_providers

        cleaned_roles: dict[str, str] = {}
        for rkey, rsel in user_roles.items():
            if not isinstance(rsel, str) or not rsel.strip():
                raise ValueError(f"Invalid selector for role {rkey!r}")
            assert_selector_allowed(uid, rsel)
            cleaned_roles[str(rkey)] = rsel.strip()

        role_defs = self.list_roles()
        full_selectors = self._registered_selectors(role_defs, cleaned_roles)
        # Merge visible platform providers (if referenced) with user's providers for validation
        visible_for_resolve = {
            **dict(platform_models.get("providers") or {}),
            **cleaned_providers,
        }
        if cleaned_providers:
            # When user supplies full models definition, validate against their declared providers + platform oauth
            visible_for_resolve = {
                **{
                    k: v
                    for k, v in (platform_models.get("providers") or {}).items()
                    if k in oauth_ids
                },
                **cleaned_providers,
            }

        for rdef in role_defs:
            rid = rdef["id"]
            resolved, err = resolve_user_role_selector(
                uid, rid, full_selectors, role_defs, visible_for_resolve
            )
            if strict_all_roles and (err is not None or resolved is None):
                raise ValueError(f"Role {rid}: {err}")

        # Merge into shared Bun runtime without interrupting in-flight sessions
        with self._byok_lock:
            merged_models = self._collect_all_multi_user_providers(
                platform_models,
                override_uid=uid,
                override_user_models=cleaned_models,
            )
            prev_suppress = self._suppress_settings_persist
            self._suppress_settings_persist = True
            try:
                self._raw_call(
                    IPCMethod.CONFIGURE,
                    models=merged_models,
                    roles=platform_roles,
                )
            finally:
                self._suppress_settings_persist = prev_suppress
            self._write_user_llm(uid, cleaned_models, cleaned_roles)
        return self._build_user_catalog(uid)

    def _route_execution(
        self, uid: str, method: IPCMethod, params: dict[str, Any]
    ) -> None:
        raw_cat = self._raw_call(IPCMethod.CATALOG)
        provider_ids = {p["id"] for p in raw_cat.get("providers") or ()}

        def namespaced(selector: str) -> str:
            return rewrite_selector_to_namespaced(
                uid, selector, namespaced_providers=provider_ids
            )

        params["user_id"] = uid
        if params.get("selector"):
            params["selector"] = namespaced(params["selector"])
            if method == IPCMethod.GENERATE:
                return

        models, selectors, _ = self._effective_user_definitions(uid, raw_cat)
        if method == IPCMethod.CREATE_SESSION:
            # Bun creates children and compacts sessions without another Python request.
            params["role_selectors"] = {
                role: namespaced(selector) for role, selector in selectors.items()
            }
        if not params.get("selector"):
            role = str(params.get("role") or "default")
            platform_models, _ = self._load_platform_llm()
            providers = {
                **(platform_models.get("providers") or {}),
                **(models.get("providers") or {}),
            }
            resolved, err = resolve_user_role_selector(
                uid, role, selectors, self.list_roles(), providers
            )
            if err is not None or resolved is None:
                raise RuntimeError(f"Role {role}: {err}")
            selector = f"{resolved['provider']}/{resolved['model']}"
            if thinking := resolved.get("thinkingLevel"):
                selector += f":{thinking}"
            params["selector"] = namespaced(selector)

    def stream(self, method: IPCMethod, *, on_sent=None, **params):
        uid = str(
            params.pop("user_id", None) or get_current_user_id() or DEFAULT_USER_ID
        )
        if not is_multi_user_uid(uid):
            yield from self._raw_stream(method, on_sent=on_sent, **params)
            return

        # Multi-user BYOK routing & cross-user guard
        if method in (IPCMethod.GENERATE, IPCMethod.CREATE_SESSION):
            self._route_execution(uid, method, params)
            yield from self._raw_stream(method, on_sent=on_sent, **params)
            return

        if method in (
            IPCMethod.CATALOG,
            IPCMethod.INFO,
            IPCMethod.CONFIGURE,
            IPCMethod.DISCOVER,
            IPCMethod.PROVIDER_SET,
            IPCMethod.PROVIDER_REMOVE,
            IPCMethod.MODELS_SET,
            IPCMethod.ROLE_SET,
            IPCMethod.CREDENTIALS,
            IPCMethod.LOGOUT,
        ):
            result = self._handle_multi_user_control(uid, method, params)
            if on_sent is not None:
                on_sent()
            yield {"type": RuntimeFrameType.RESULT, "result": result}
            return

        yield from self._raw_stream(method, on_sent=on_sent, **params)

    def _handle_multi_user_control(
        self, uid: str, method: IPCMethod, params: dict[str, Any]
    ) -> dict[str, Any]:
        if method in (IPCMethod.CATALOG, IPCMethod.INFO):
            cat = self._build_user_catalog(uid)
            if method == IPCMethod.INFO:
                return {
                    "providers": [
                        {
                            "id": p["id"],
                            "auth": p["auth"],
                            "configured": p["configured"],
                            "source": p["source"],
                        }
                        for p in cat["providers"]
                    ],
                    "role_definitions": cat["role_definitions"],
                    "roles": cat["roles"],
                    "role_errors": cat["role_errors"],
                }
            return cat

        if method == IPCMethod.CONFIGURE:
            raw_models = params.get("models")
            raw_roles = params.get("roles")
            if isinstance(raw_models, str) or isinstance(raw_roles, str):
                raise ValueError(
                    "Multi-user configuration requires structured JSON objects"
                )
            cat = self._apply_user_configuration(uid, raw_models or {}, raw_roles or {})
            return {
                "providers": [
                    {
                        "id": p["id"],
                        "auth": p["auth"],
                        "configured": p["configured"],
                        "source": p["source"],
                    }
                    for p in cat["providers"]
                ],
                "role_definitions": cat["role_definitions"],
                "roles": cat["roles"],
                "role_errors": cat["role_errors"],
            }

        if method == IPCMethod.DISCOVER:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            platform_models, _ = self._load_platform_llm()
            u_models, _ = self._read_user_llm(uid)
            if u_models and clean_pid in (u_models.get("providers") or {}):
                raise ValueError(
                    "BYOK 提供方已禁用远程模型自动发现，请显式配置模型列表"
                )
            if clean_pid not in (platform_models.get("providers") or {}):
                raise ValueError(
                    "BYOK 提供方已禁用远程模型自动发现，请显式配置模型列表"
                )
            return self._raw_call(IPCMethod.DISCOVER, provider=clean_pid)

        raw_cat = self._raw_call(IPCMethod.CATALOG)
        models, roles, _ = self._effective_user_definitions(uid, raw_cat)
        u_models_saved, u_roles_saved = self._read_user_llm(uid)
        edit_models = (
            deepcopy(u_models_saved) if u_models_saved is not None else deepcopy(models)
        )
        edit_roles = dict(u_roles_saved) if u_roles_saved is not None else dict(roles)

        if method == IPCMethod.PROVIDER_SET:
            clean_pid = assert_provider_id_allowed(uid, str(params.get("id") or ""))
            existing = deepcopy(
                (edit_models.get("providers") or {}).get(clean_pid) or {}
            )
            if "definition" in params and isinstance(params["definition"], Mapping):
                next_def = deepcopy(dict(params["definition"]))
            else:
                next_def = {**existing}
                if "base_url" in params and params["base_url"] is not None:
                    next_def["baseUrl"] = str(params["base_url"]).strip().rstrip("/")
                if "api" in params and params["api"] is not None:
                    next_def["api"] = params["api"]
                if "auth" in params and params["auth"] is not None:
                    next_def["auth"] = params["auth"]
            validate_byok_provider_definition(
                uid, clean_pid, next_def, require_models=True
            )
            edit_models.setdefault("providers", {})[clean_pid] = next_def
            return self._apply_user_configuration(
                uid, edit_models, edit_roles, strict_all_roles=False
            )

        if method == IPCMethod.MODELS_SET:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            if clean_pid not in (edit_models.get("providers") or {}):
                raise KeyError(f"Unknown provider: {clean_pid}")
            new_models = list(params.get("models") or ())
            if not new_models:
                raise ValueError("至少保留一个模型")
            edit_models["providers"][clean_pid]["models"] = deepcopy(new_models)
            return self._apply_user_configuration(
                uid, edit_models, edit_roles, strict_all_roles=False
            )

        if method == IPCMethod.PROVIDER_REMOVE:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            provs = edit_models.get("providers") or {}
            if clean_pid not in provs:
                raise KeyError(f"Unknown provider: {clean_pid}")
            del provs[clean_pid]
            return self._apply_user_configuration(
                uid, edit_models, edit_roles, strict_all_roles=False
            )

        if method == IPCMethod.ROLE_SET:
            role_name = str(params.get("role") or "")
            selector = str(params.get("selector") or "")
            assert_selector_allowed(uid, selector)
            edit_roles[role_name] = selector
            return self._apply_user_configuration(
                uid, edit_models, edit_roles, strict_all_roles=False
            )

        if method == IPCMethod.CREDENTIALS:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            key = str(params.get("key") or "")
            platform_models, platform_roles = self._load_platform_llm()
            if clean_pid in self._platform_oauth_ids(platform_models):
                raise ValueError("OAuth 共享提供方不支持设置个人 API Key")
            ns_id = namespace_provider_id(uid, clean_pid)
            with self._byok_lock:
                res = self._raw_call(IPCMethod.CREDENTIALS, provider=ns_id, key=key)
                # Ensure ns_id exists in merged models.yml so configured status & execution route to user's key
                merged = self._collect_all_multi_user_providers(platform_models)
                if ns_id not in merged["providers"] and clean_pid in (
                    edit_models.get("providers") or {}
                ):
                    merged["providers"][ns_id] = deepcopy(
                        edit_models["providers"][clean_pid]
                    )
                if ns_id in merged["providers"]:
                    prev_suppress = self._suppress_settings_persist
                    self._suppress_settings_persist = True
                    try:
                        self._raw_call(
                            IPCMethod.CONFIGURE,
                            models=merged,
                            roles=platform_roles,
                        )
                    finally:
                        self._suppress_settings_persist = prev_suppress
            return res

        if method == IPCMethod.LOGOUT:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            ns_id = namespace_provider_id(uid, clean_pid)
            return self._raw_call(IPCMethod.LOGOUT, provider=ns_id)

        raise ValueError(f"Unsupported control method: {method}")

    def call(self, method: IPCMethod, **params) -> dict[str, Any]:
        for message in self.stream(method, **params):
            if message["type"] == RuntimeFrameType.RESULT:
                return message["result"]
        if method in (IPCMethod.CANCEL, IPCMethod.CLOSE_SESSION):
            return {}
        raise RuntimeError("Agent runtime returned no result")

    def cancel(self, session_id: str):
        return self._raw_call(IPCMethod.CANCEL, session_id=session_id)

    def close(self):
        with self._lock:
            process = self._process
            self._closed = True
        if process is None:
            return
        if process.poll() is None:
            assert process.stdin is not None
            with self._write_lock:
                process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if self._reader is not None:
            self._reader.join()
        if self._shared_dir is not None:
            shutil.rmtree(self._shared_dir / "workspaces", ignore_errors=True)
            (self._shared_dir / "bootstrap.json").unlink(missing_ok=True)
            for stale in self._shared_dir.glob("models-*.yml"):
                stale.unlink(missing_ok=True)
