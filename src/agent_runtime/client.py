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

from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from config import AppConfig
from core.agent_types import IPCMethod, RuntimeFrameType
from core.byok import (
    PROVIDER_ID_RE,
    USE_PERSONAL_LLM,
    assert_provider_id_allowed,
    assert_selector_allowed,
    namespace_provider_id,
    parse_namespaced_provider,
    resolve_user_role_selector,
    rewrite_selector_to_namespaced,
    split_selector_thinking,
    validate_byok_provider_definition,
)
from core.context import (
    require_user_id,
    runtime_shared_dir,
    user_context,
    user_settings_path,
    validate_user_id,
)
from core.scheduler.telemetry import current_task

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
        config: AppConfig | None = None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self._settings = settings
        self._telemetry = telemetry
        self._config = config or AppConfig(data_dir=self.data_dir)
        self._shared_dir: Path | None = None
        self._reader: threading.Thread | None = None
        self._process = None
        self._lock = threading.RLock()
        self._byok_lock = threading.RLock()
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict[str, queue.Queue] = {}
        self._reader_error: str | None = None
        self._closed = False
        self._callback_handler: Callable[[dict[str, Any]], Any] | None = None
        self._roles_lock = threading.RLock()
        self._roles = {
            "default": {"id": "default", "title": "默认", "input": ["text"]},
            "compaction": {
                "id": "compaction",
                "title": "上下文压缩",
                "input": ["text"],
            },
        }
        self._role_owners: dict[str, str] = {}

    @staticmethod
    def _selector_alias(pattern: str) -> tuple[str | None, str]:
        pattern, level = split_selector_thinking(pattern)
        suffix = f":{level}" if level else ""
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
        for role in self._affected_roles(selectors):
            replacement = (
                self._default_selector(saved) if role == "default" else "@default"
            )
            selectors[role] = replacement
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
        with self._roles_lock:
            _, platform_roles = self._load_platform_llm()
            selectors = self._role_selectors(platform_roles)
            roles = self.list_roles()
        self._raw_call(IPCMethod.ROLES_SYNC, roles=roles, selectors=selectors)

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
        with self._byok_lock:
            if self._closed:
                raise RuntimeError("Agent runtime is closed")
            with self._roles_lock:
                if role in self._roles:
                    raise ValueError(f"Role {role!r} is already registered")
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
        with self._byok_lock:
            with self._roles_lock:
                removed = {
                    role: self._roles[role]
                    for role, registered_owner in self._role_owners.items()
                    if registered_owner == owner
                }
                if not removed:
                    return
                for role in removed:
                    del self._roles[role]
                    del self._role_owners[role]
            try:
                self._sync_roles()
            except Exception:
                with self._roles_lock:
                    self._roles.update(removed)
                    self._role_owners.update({role: owner for role in removed})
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
        if not PROVIDER_ID_RE.fullmatch(pid) or parse_namespaced_provider(pid):
            raise ValueError("Invalid platform provider ID")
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
        cfg = self._config.platform_llm
        if cfg:
            models, roles, api_key = self._build_platform_llm_from_config(cfg)
            if models:
                return {
                    "provider_id": next(iter(models["providers"])),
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
        if api_key is None or provider_id is None:
            previous = self._load_platform_llm_record()
            if api_key is None:
                api_key = previous["api_key"]
            if provider_id is None:
                provider_id = previous["provider_id"]
        provider = models["providers"][provider_id]
        data = {
            "provider_id": provider_id,
            "api_key": api_key,
            "base_url": provider["baseUrl"],
            "api": provider["api"],
            "models": provider["models"],
            "roles": dict(roles),
        }
        self._config.save_section("platform_llm", data)

    def get_platform_llm(self) -> dict[str, Any]:
        with self._byok_lock:
            catalog = self._build_user_catalog(
                require_user_id(), editing=False, system=True
            )
            return {**catalog, "api_key": self._load_platform_llm_record()["api_key"]}

    def update_platform_llm(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        with self._byok_lock:
            previous = self._load_platform_llm_record()
            old_id = previous["provider_id"]
            pid = str(payload.get("provider_id", old_id)).strip()
            if (
                not pid
                or not PROVIDER_ID_RE.fullmatch(pid)
                or parse_namespaced_provider(pid)
            ):
                raise ValueError("Invalid platform provider ID")
            models = payload.get("models", previous["models"])
            providers = models.get("providers") if isinstance(models, Mapping) else None
            if not isinstance(providers, Mapping) or len(providers) != 1:
                raise ValueError("Configure one platform provider")
            provider = providers.get(pid, providers.get(old_id))
            if provider is None:
                raise ValueError(
                    "The provider ID does not match the model configuration"
                )
            base_url = (
                str(payload.get("base_url", provider.get("baseUrl") or ""))
                .strip()
                .rstrip("/")
            )
            api = str(
                payload.get("api", provider.get("api") or "openai-completions")
            ).strip()
            entries = provider.get("models")
            if not base_url or not api or not isinstance(entries, list) or not entries:
                raise ValueError("Configure a platform endpoint, API and model list")
            if any(
                not isinstance(m, Mapping)
                or not isinstance(m.get("id"), str)
                or not m["id"].strip()
                for m in entries
            ):
                raise ValueError("Each platform model needs an ID")
            roles = dict(payload.get("roles", previous["roles"]))
            if pid != old_id:
                roles = {
                    name: ",".join(
                        pid + part.strip()[len(old_id) :]
                        if part.strip().startswith(old_id + "/")
                        else part.strip()
                        for part in selector.split(",")
                    )
                    for name, selector in roles.items()
                }
            roles.setdefault("default", f"{pid}/{entries[0]['id']}")
            key = payload.get("api_key", previous["api_key"]).strip()
            candidate, roles, key = self._build_platform_llm_from_config(
                {
                    "provider_id": pid,
                    "base_url": base_url,
                    "api": api,
                    "models": entries,
                    "roles": roles,
                    "api_key": key,
                }
            )
            selectors = self._role_selectors(roles)
            for selector in roles.values():
                for branch in selector.split(","):
                    if parse_namespaced_provider(branch.strip().partition("/")[0]):
                        raise ValueError("Platform roles cannot use personal providers")
            merged = self._collect_all_multi_user_providers(candidate)
            self._raw_call(IPCMethod.CONFIGURE, models=merged, roles=selectors)
            changed = key != previous["api_key"] or pid != old_id
            try:
                if changed:
                    self._set_platform_key(pid, key)
                    if pid != old_id:
                        self._set_platform_key(old_id, "")
                self._save_platform_llm(candidate, roles, provider_id=pid, api_key=key)
            except Exception:
                if changed:
                    if pid != old_id:
                        self._set_platform_key(pid, "")
                    self._set_platform_key(old_id, previous["api_key"])
                self._sync_providers(previous["models"], previous["roles"])
                raise
            return self.get_platform_llm()

    def _set_platform_key(self, provider: str, key: str) -> None:
        if key:
            self._raw_call(IPCMethod.CREDENTIALS, provider=provider, key=key)
        else:
            self._raw_call(IPCMethod.LOGOUT, provider=provider)

    def _sync_providers(self, models, roles, **overrides) -> None:
        self._raw_call(
            IPCMethod.CONFIGURE,
            models=self._collect_all_multi_user_providers(models, **overrides),
            roles=self._role_selectors(roles),
            allow_unresolved_roles=True,
        )

    def _settings_store(self, uid: str):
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
        self, uid: str, models: Mapping[str, Any] | None, roles: Mapping[str, str]
    ) -> None:
        payload: dict[str, Any] = {"llm.roles": dict(roles)}
        if models is not None:
            payload["llm.models"] = deepcopy(dict(models))
        if self._settings is not None:
            with user_context(uid):
                self._settings.set_many(payload)
        else:
            self._settings_store(uid).update(payload)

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
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and (child / "settings.json").is_file()
                ):
                    try:
                        uids.add(validate_user_id(child.name))
                    except ValueError:
                        continue
        if override_uid:
            uids.add(override_uid)
        for cred_key in saved_creds:
            parsed = parse_namespaced_provider(cred_key)
            if parsed is not None:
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
        creds.pop(rec["provider_id"], None)
        if rec.get("api_key") and rec.get("provider_id"):
            creds[str(rec["provider_id"])] = {
                "type": "api_key",
                "key": str(rec["api_key"]),
            }
        with self._roles_lock:
            bootstrap: dict[str, Any] = {
                "credentials": creds,
                "registered_roles": self.list_roles(),
                "roles": self._role_selectors(platform_roles),
            }
        if merged_models.get("providers"):
            bootstrap["models"] = merged_models
        if self._telemetry is not None:
            bootstrap["telemetry"] = self._telemetry.config().to_runtime_dict()
        return bootstrap

    def configure_telemetry(self, config: dict[str, Any]) -> None:
        with self._lock:
            if (
                self._closed
                or self._process is None
                or self._process.poll() is not None
            ):
                return
        self._raw_call(IPCMethod.TELEMETRY_CONFIGURE, **config)

    def _persist(self, message):
        # Runtime settings describe the merged catalog, not a personal profile.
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
        try:
            request: dict[str, Any] = {
                "id": request_id,
                "method": method,
                "params": params,
            }
            carrier: dict[str, str] = {}
            TraceContextTextMapPropagator().inject(carrier)
            if parent := carrier.get("traceparent"):
                request["traceparent"] = parent
            if task := current_task():
                request["task"] = task
            with self._write_lock:
                process = self._process
                assert process is not None and process.stdin is not None
                process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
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

    def _use_personal(self, uid: str) -> bool:
        if self._settings is None:
            return self._settings_store(uid).get(USE_PERSONAL_LLM) is True
        with user_context(uid):
            return self._settings.get(USE_PERSONAL_LLM) is True

    def _effective_user_definitions(
        self, uid: str, raw_catalog: Mapping[str, Any], *, personal: bool = True
    ) -> tuple[dict[str, Any], dict[str, str], bool]:
        platform_models, platform_roles = self._load_platform_llm()
        if not personal:
            return platform_models, self._role_selectors(platform_roles), False
        models, roles = self._read_user_llm(uid)
        custom = models is not None and isinstance(models.get("providers"), Mapping)
        if not custom:
            models = platform_models
            roles = {**platform_roles, **(roles or {})}
        return models, self._role_selectors(roles or {}), custom

    def _build_user_catalog(
        self, uid: str, *, editing: bool = True, system: bool = False
    ) -> dict[str, Any]:
        raw_cat = self._raw_call(IPCMethod.CATALOG)
        personal = not system and (editing or self._use_personal(uid))
        models, selectors, has_custom = self._effective_user_definitions(
            uid, raw_cat, personal=personal
        )
        raw_providers_by_id = {
            item["id"]: item for item in (raw_cat.get("providers") or ())
        }

        visible_providers: list[dict[str, Any]] = []
        for pid, pdef in (models.get("providers") or {}).items():
            ns_id = namespace_provider_id(uid, pid)
            ns_entry = raw_providers_by_id.get(ns_id) if personal else None
            plat_entry = raw_providers_by_id.get(pid)
            auth_mode = str(pdef.get("auth") or "apiKey")
            if ns_entry is not None:
                configured = bool(ns_entry.get("configured"))
                source = ns_entry.get("source", "project")
            elif (
                not has_custom
                and plat_entry is not None
                and (not editing or auth_mode == "oauth")
            ):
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

        u_models_saved, u_roles_saved = (
            self._read_user_llm(uid) if editing else (None, None)
        )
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
            # Personal keys are validated above and saved via the credentials service.
            if pdef.get("apiKey") in ("", None):
                cleaned_providers[clean_pid].pop("apiKey", None)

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

        self._sync_providers(
            platform_models,
            platform_roles,
            override_uid=uid,
            override_user_models=cleaned_models,
        )
        try:
            self._write_user_llm(uid, cleaned_models, cleaned_roles)
        except Exception:
            self._sync_providers(platform_models, platform_roles)
            raise
        return self._build_user_catalog(uid)

    def _route_execution(
        self, uid: str, method: IPCMethod, params: dict[str, Any]
    ) -> bool:
        personal = self._use_personal(uid)
        raw_cat = self._raw_call(IPCMethod.CATALOG) if personal else {}
        models, selectors, custom = self._effective_user_definitions(
            uid, raw_cat, personal=personal
        )
        providers = models["providers"]
        available = {p["id"] for p in raw_cat.get("providers", ())}
        if custom:
            for provider in providers:
                if namespace_provider_id(uid, provider) not in available:
                    raise RuntimeError(f"Personal provider is unavailable: {provider}")

        def namespaced(selector: str) -> str:
            return rewrite_selector_to_namespaced(
                uid, selector, namespaced_providers=available
            )

        role = str(params.get("role") or "default")
        if params.get("selector"):
            selectors = {**selectors, role: params["selector"]}
        resolved, err = resolve_user_role_selector(
            uid, role, selectors, self.list_roles(), providers
        )
        if err is not None or resolved is None:
            raise RuntimeError(f"Role {role}: {err}")
        selector = f"{resolved['provider']}/{resolved['model']}"
        if thinking := resolved.get("thinkingLevel"):
            selector += f":{thinking}"
        params["user_id"] = uid
        params["selector"] = namespaced(selector)
        if method == IPCMethod.CREATE_SESSION:
            params["role_selectors"] = {
                name: namespaced(value) for name, value in selectors.items()
            }
        return params["selector"].startswith(f"u{uid}_")

    def stream(self, method: IPCMethod, *, on_sent=None, on_route=None, **params):
        if method == IPCMethod.IMPORT_CREDENTIALS:
            yield from self._raw_stream(method, on_sent=on_sent, **params)
            return
        uid = require_user_id()
        if params.pop("user_id", uid) != uid:
            raise PermissionError("User context mismatch")

        # Multi-user BYOK routing & cross-user guard
        if method in (IPCMethod.GENERATE, IPCMethod.CREATE_SESSION):
            with self._byok_lock:
                byok = self._route_execution(uid, method, params)
                if on_route is not None:
                    on_route(byok)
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
            with self._byok_lock:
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
            cat = self._build_user_catalog(uid, editing=bool(params.get("editing")))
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

        models, roles, _ = self._effective_user_definitions(uid, {})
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
            selector = str(params.get("selector") or "").strip()
            assert_selector_allowed(uid, selector)
            if role_name not in roles:
                raise ValueError(f"Unknown role: {role_name}")
            role_defs = self.list_roles()
            next_roles = {**roles, role_name: selector}
            for name in next_roles:
                _, error = resolve_user_role_selector(
                    uid, name, next_roles, role_defs, models["providers"]
                )
                if error and (
                    name == role_name
                    or not resolve_user_role_selector(
                        uid, name, roles, role_defs, models["providers"]
                    )[1]
                ):
                    raise ValueError(f"Role {name}: {error}")
            self._write_user_llm(
                uid, None, {**(u_roles_saved or {}), role_name: selector}
            )
            return self._build_user_catalog(uid)

        if method == IPCMethod.CREDENTIALS:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            key = str(params.get("key") or "")
            platform_models, platform_roles = self._load_platform_llm()
            if clean_pid in self._platform_oauth_ids(platform_models):
                raise ValueError("OAuth 共享提供方不支持设置个人 API Key")
            ns_id = namespace_provider_id(uid, clean_pid)
            if not key.strip():
                raise ValueError("An API key is required")
            res = self._raw_call(IPCMethod.CREDENTIALS, provider=ns_id, key=key.strip())
            self._sync_providers(platform_models, platform_roles)
            return res

        if method == IPCMethod.LOGOUT:
            clean_pid = assert_provider_id_allowed(
                uid, str(params.get("provider") or "")
            )
            ns_id = namespace_provider_id(uid, clean_pid)
            result = self._raw_call(IPCMethod.LOGOUT, provider=ns_id)
            self._sync_providers(*self._load_platform_llm())
            return result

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
