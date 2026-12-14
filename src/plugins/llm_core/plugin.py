"""Provide LLM catalog, configuration, credentials, and device login services."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from agent_runtime.client import RuntimeClient
from core.agent_types import IPCMethod, RuntimeFrameType
from core.byok import (
    assert_provider_id_allowed,
    assert_selector_allowed,
    namespace_provider_id,
    split_selector_thinking,
)
from core.context import require_user_id
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from integrations.opencode_go import (
    OpenCodeGoError,
    poll_device_token,
    start_device_flow,
)

logger = logging.getLogger("lecture_agent.plugin.llm")


class ProviderAuth(StrEnum):
    NONE = "none"
    API_KEY = "apiKey"
    OAUTH = "oauth"


class CredentialType(StrEnum):
    API_KEY = "api_key"
    OAUTH = "oauth"


class ProviderSource(StrEnum):
    CONFIG = "config"
    PROJECT = "project"


@dataclass
class LoginFlow:
    """One OpenCode device authorization in flight."""

    provider: str
    flow: Any
    cancel: threading.Event
    expires_at: float
    thread: threading.Thread | None = None


class LLMService:
    _handles_quota = True

    def __init__(self, plugin: LLMPlugin) -> None:
        self._plugin = plugin

    def _runtime(self) -> RuntimeClient:
        runtime = self._plugin._runtime
        if runtime is None:
            raise RuntimeError("The LLM runtime is unavailable")
        return runtime

    def call(self, method: IPCMethod, **params: Any) -> dict[str, Any]:
        return self._plugin._call(method, **params)

    def stream(self, method: IPCMethod, **params: Any):
        return self._plugin._stream(method, **params)

    def register_role(
        self,
        owner: str,
        role: str,
        title: str,
        *,
        input: tuple[str, ...] = ("text",),
        default_selector: str | None = None,
    ) -> None:
        self._runtime().register_role(
            owner, role, title, input=input, default_selector=default_selector
        )

    def unregister_roles(self, owner):
        self._runtime().unregister_roles(owner)

    def list_roles(self):
        return self._runtime().list_roles()

    def set_callback_handler(self, handler):
        self._runtime().set_callback_handler(handler)

    def cancel(self, session_id):
        return self._runtime().cancel(session_id)

    def configure_telemetry(self, config):
        self._runtime().configure_telemetry(config)

    def close(self):
        self._runtime().close()

    def catalog(self):
        return self._plugin.catalog()

    def configure(self, models, roles):
        self._plugin._call(IPCMethod.CONFIGURE, models=models, roles=roles)
        return self.catalog()

    def discover(self, provider):
        return self._plugin.discover(provider)

    def named_provider(self, provider):
        return self._plugin.named_provider(provider)

    def set_provider(self, provider, **definition):
        return self._plugin.set_provider(provider, **definition)

    def remove_provider(self, provider):
        return self._plugin.remove_provider(provider)

    def set_models(self, provider, models):
        return self._plugin.set_models(provider, models)

    def set_role(self, role, selector):
        return self._plugin.set_role(role, selector)

    def set_credentials(self, provider, key):
        return self._plugin.set_credentials(provider, key)

    def delete_credentials(self, provider):
        return self._plugin.delete_credentials(provider)

    def opencode_login(self, provider, *, force=False):
        return self._plugin.opencode_login(provider, force=force)

    def opencode_cancel(self):
        return self._plugin.opencode_cancel()

    def get_platform_llm(self):
        return self._runtime().get_platform_llm()

    def update_platform_llm(self, payload: Mapping[str, Any]):
        return self._runtime().update_platform_llm(payload)


class LLMPlugin(Plugin):
    id = "llm"
    permissions = (
        PermissionSpec("llm.catalog.read", "查看模型目录", Decision.ALLOW),
        PermissionSpec("llm.configuration.write", "修改模型配置", Decision.ALLOW),
        PermissionSpec("llm.credentials.write", "管理个人模型凭据", Decision.ALLOW),
        PermissionSpec("llm.opencode.manage", "管理 OpenCode 授权"),
    )
    requires = ("settings",)
    optional_requires = ("telemetry",)
    provides = ("llm",)

    def __init__(self) -> None:
        self._runtime: RuntimeClient | None = None
        self._telemetry: Any = None
        self._unsubscribe_telemetry = None
        self._login_lock = threading.RLock()
        self._login: LoginFlow | None = None
        self._login_status = ""
        self._ctx: PluginContext | None = None
        self._settings: Any = None
        self._session_byok: dict[tuple[str, str], bool] = {}

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=32)
        self._telemetry = ctx.service("telemetry")
        app_cfg = ctx.service("app_config")
        self._runtime = RuntimeClient(
            ctx.data_dir,
            settings=self._settings,
            telemetry=self._telemetry,
            config=app_cfg,
        )
        service = LLMService(self)
        if self._telemetry is not None:
            self._unsubscribe_telemetry = self._telemetry.on_config_change(
                lambda cfg: service.configure_telemetry(cfg.to_runtime_dict()),
                owner=self.id,
            )
        ctx.register_service("llm", service)

    def catalog(self) -> dict[str, Any]:
        result = self._call(IPCMethod.CATALOG)
        if (
            self._ctx
            and self._ctx.can("admin.panel.open")
            and self._ctx.can("llm.opencode.manage")
        ):
            return self._with_login_state(result)
        return {**result, "login": None, "login_status": ""}

    def discover(self, provider: str) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        return self._call(IPCMethod.DISCOVER, provider=provider)

    def named_provider(self, provider: str) -> dict[str, Any]:
        return next(
            item
            for item in self.catalog().get("providers", [])
            if item["id"] == provider
        )

    def set_provider(self, provider: str, **definition: Any) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        if "base_url" in definition:
            definition["baseUrl"] = definition.pop("base_url").strip().rstrip("/")
        if set(definition) <= {"baseUrl", "api", "auth"}:
            if "baseUrl" in definition:
                definition["base_url"] = definition.pop("baseUrl")
            return self._call(IPCMethod.PROVIDER_SET, id=provider, **definition)
        catalog = self._call(IPCMethod.CATALOG)
        current = catalog["definitions"]["models"]["providers"].get(provider, {})
        return self._call(
            IPCMethod.PROVIDER_SET, id=provider, definition={**current, **definition}
        )

    def remove_provider(self, provider: str) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        return self._call(IPCMethod.PROVIDER_REMOVE, provider=provider)

    def set_models(
        self, provider: str, models: list[Mapping[str, Any]]
    ) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        return self._call(IPCMethod.MODELS_SET, provider=provider, models=models)

    def set_role(self, role: str, selector: str) -> dict[str, Any]:
        uid = require_user_id()
        assert_selector_allowed(uid, selector)
        return self._call(IPCMethod.ROLE_SET, role=role, selector=selector)

    def set_credentials(self, provider: str, key: str) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        return (
            self._call(IPCMethod.CREDENTIALS, provider=provider, key=key)
            if key.strip()
            else self.delete_credentials(provider)
        )

    def delete_credentials(self, provider: str) -> dict[str, Any]:
        uid = require_user_id()
        assert_provider_id_allowed(uid, provider)
        return self._call(IPCMethod.LOGOUT, provider=provider)

    def opencode_login(self, provider: str, *, force: bool = False) -> dict[str, Any]:
        return self._with_login_state(self._start_login(provider, force=force))

    def opencode_cancel(self) -> dict[str, Any]:
        self._cancel_login()
        with self._login_lock:
            self._login_status = "已取消授权．"
        return {
            "ok": True,
            "message": "已取消授权．",
            "login": None,
            "login_status": "已取消授权．",
        }

    def teardown(self) -> None:
        if self._unsubscribe_telemetry is not None:
            self._unsubscribe_telemetry()
            self._unsubscribe_telemetry = None
            self._telemetry.unregister_owner(self.id)
        self._telemetry = None
        self._cancel_login()
        if self._runtime is not None:
            self._runtime.close()
        self._runtime = None
        self._session_byok.clear()
        self._ctx = None
        self._settings = None

    def _quota(self) -> Any:
        return self._ctx.service("quota") if self._ctx is not None else None

    def _is_byok_for_user(
        self, uid: str, *, role: str = "", provider_or_model: str = ""
    ) -> bool:
        target = provider_or_model.strip()
        if role:
            if self._runtime is None:
                raise RuntimeError("The LLM runtime is unavailable")
            selectors = self._settings.get("llm.roles", user_id=uid) or {}
            defaults = {
                item["id"]: item.get("default_selector", "@default")
                for item in self._runtime.list_roles()
            }
            seen: set[str] = set()
            while role not in seen:
                seen.add(role)
                selector = selectors.get(role, defaults.get(role, "@default"))
                target, _ = split_selector_thinking(selector.split(",", 1)[0])
                if target == "*":
                    role = "default"
                elif target.startswith("@"):
                    role = target[1:]
                elif target.startswith("pi/"):
                    role = target[3:]
                else:
                    break
            else:
                return False
            if "/" not in target:
                return False
        provider = target.partition("/")[0]
        if not provider:
            return False
        if provider.startswith(f"u{uid}_"):
            return True
        models = self._settings.get("llm.models", user_id=uid) or {}
        if provider in (models.get("providers") or {}):
            return True
        if role:
            load_creds = getattr(self._runtime, "_load_saved_credentials", None)
            return (
                callable(load_creds)
                and namespace_provider_id(uid, provider) in load_creds()
            )
        return False

    def _stream(self, method: IPCMethod, **params: Any):
        if self._runtime is None:
            raise RuntimeError("The LLM runtime is unavailable")
        if method == IPCMethod.IMPORT_CREDENTIALS:
            yield from self._runtime.stream(method, **params)
            return
        uid = require_user_id()
        if params.get("user_id", uid) != uid:
            raise PermissionError("User context mismatch")
        quota = self._quota()
        byok_guess = False
        if method in (IPCMethod.GENERATE, IPCMethod.CREATE_SESSION):
            byok_guess = self._is_byok_for_user(
                uid, role=str(params.get("role") or "default")
            )
            if quota is not None:
                quota.precheck_llm(user_id=uid, is_byok=byok_guess)
        elif method == IPCMethod.RUN:
            sid = str(params.get("session_id") or "")
            byok_guess = self._session_byok.get((uid, sid), False)
            if quota is not None:
                quota.precheck_llm(user_id=uid, is_byok=byok_guess)

        stream_fn = getattr(self._runtime, "stream", None)
        frames = (
            stream_fn(method, **params)
            if callable(stream_fn)
            else [
                {
                    "type": RuntimeFrameType.RESULT,
                    "result": self._runtime.call(method, **params),
                }
            ]
        )
        for frame in frames:
            if frame.get("type") == RuntimeFrameType.RESULT:
                res = frame.get("result") or {}
                if method == IPCMethod.CREATE_SESSION:
                    sid = str(params.get("id") or res.get("id") or "")
                    model_str = str(res.get("model") or "")
                    self._session_byok[uid, sid] = byok_guess or self._is_byok_for_user(
                        uid, provider_or_model=model_str
                    )
                elif method == IPCMethod.CLOSE_SESSION:
                    self._session_byok.pop(
                        (uid, str(params.get("session_id") or "")), None
                    )
                elif (
                    method == IPCMethod.GENERATE
                    and quota is not None
                    and not res.get("error")
                ):
                    prov = str(res.get("provider") or res.get("model") or "")
                    is_byok = byok_guess or self._is_byok_for_user(
                        uid, provider_or_model=prov
                    )
                    usage = res.get("usage") or {}
                    quota.charge_llm_usage(
                        user_id=uid,
                        is_byok=is_byok,
                        input_tokens=int(
                            usage.get("input") or usage.get("input_tokens") or 0
                        ),
                        output_tokens=int(
                            usage.get("output") or usage.get("output_tokens") or 0
                        ),
                        total_tokens=int(
                            usage.get("totalTokens") or usage.get("total_tokens") or 0
                        ),
                        reason=f"llm_generate:{params.get('role') or 'default'}",
                        ref_key=str(params.get("session_id") or ""),
                    )
                elif (
                    method == IPCMethod.RUN
                    and quota is not None
                    and not res.get("error")
                ):
                    sid = str(params.get("session_id") or "")
                    is_byok = self._session_byok.get((uid, sid), byok_guess)
                    quota.charge_llm_usage(
                        user_id=uid,
                        is_byok=is_byok,
                        input_tokens=int(res.get("input_tokens") or 0),
                        output_tokens=int(res.get("output_tokens") or 0),
                        total_tokens=int(res.get("total_tokens") or 0),
                        reason="agent_run",
                        ref_key=sid,
                    )
            yield frame

    def _call(self, method: IPCMethod, **params: Any) -> dict[str, Any]:
        if self._runtime is None:
            raise RuntimeError("The LLM runtime is unavailable")
        result: dict[str, Any] = {}
        for message in self._stream(method, **params):
            if message["type"] == RuntimeFrameType.RESULT:
                result = message["result"]
                break
        if method == IPCMethod.INFO:
            result["roles"] = {
                role: resolved for role, resolved in result.get("roles", {}).items()
            }
            for provider in result.get("providers", []):
                provider["auth"] = ProviderAuth(provider["auth"])
                if provider.get("source"):
                    provider["source"] = ProviderSource(provider["source"])
        return result

    # --------------------------------------------------------- opencode login

    def _with_login_state(self, result: dict[str, Any]) -> dict[str, Any]:
        with self._login_lock:
            login = self._login
            result["login"] = None
            if (
                login is not None
                and (remaining := login.expires_at - time.monotonic()) > 0
            ):
                result["login"] = {
                    "provider": login.provider,
                    "uri": login.flow.verification_uri_complete,
                    "code": login.flow.user_code,
                    "valid_for": remaining,
                }
            result["login_status"] = self._login_status
        return result

    def _cancel_login(self) -> None:
        with self._login_lock:
            login = self._login
            self._login = None
        if login is not None:
            login.cancel.set()

    def _start_login(self, provider: str, *, force: bool) -> dict[str, Any]:
        try:
            providers_by_id = {
                item["id"]: item
                for item in self._call(IPCMethod.INFO).get("providers", [])
            }
            item = providers_by_id.get(provider, {})
            if item.get("configured"):
                return {
                    "ok": False,
                    "message": "已有凭据．请先删除凭据再关联套餐．",
                    "refresh": True,
                }
            if item.get("auth") != ProviderAuth.OAUTH:
                return {
                    "ok": False,
                    "message": "请选择 OpenCode 提供方．",
                    "refresh": False,
                }
            with self._login_lock:
                login = self._login
                if (
                    login is not None
                    and not force
                    and login.expires_at > time.monotonic()
                ):
                    return {
                        "ok": True,
                        "message": (
                            "授权仍在进行．请打开授权链接并输入验证码．"
                            if login.provider == provider
                            else f"{login.provider} 的授权仍在进行．请先取消授权．"
                        ),
                        "refresh": True,
                    }
                if login is not None:
                    login.cancel.set()
                    self._login = None
            flow = start_device_flow()
            with self._login_lock:
                self._login = LoginFlow(
                    provider=provider,
                    flow=flow,
                    cancel=threading.Event(),
                    expires_at=time.monotonic() + float(flow.expires_in),
                )
                self._login_status = "等待 OpenCode 授权．"
                login = self._login
                login.thread = threading.Thread(
                    target=self._poll_login,
                    args=(login,),
                    name="opencode-device-login",
                    daemon=True,
                )
                login.thread.start()
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("failed to start the OpenCode device flow: %s", exc)
            self._cancel_login()
            return {
                "ok": False,
                "message": "无法启动 OpenCode 授权．",
                "refresh": True,
            }
        return {
            "ok": True,
            "message": "请打开授权链接并输入验证码．",
            "refresh": True,
        }

    def _poll_login(self, login: LoginFlow) -> None:
        flow = login.flow
        try:
            while time.monotonic() < login.expires_at and not login.cancel.is_set():
                tokens = poll_device_token(flow)
                if tokens is not None:
                    with self._login_lock:
                        if login.cancel.is_set():
                            return
                        self._call(
                            IPCMethod.IMPORT_CREDENTIALS,
                            provider=login.provider,
                            credential={
                                "type": CredentialType.OAUTH,
                                "access": tokens.access_token,
                                "refresh": tokens.refresh_token,
                                "expires": tokens.expires_at_ms,
                                "org_id": tokens.org_id,
                            },
                        )
                        self._login_status = "已关联 OpenCode 套餐．"
                    return
                login.cancel.wait(max(1, int(flow.interval)))
            if not login.cancel.is_set():
                self._login_status = "OpenCode 授权超时．"
        except (OpenCodeGoError, RuntimeError):
            self._login_status = "OpenCode 授权失败．"
        except Exception:
            logger.exception("OpenCode device login failed")
            self._login_status = "OpenCode 凭据保存失败．"
        finally:
            with self._login_lock:
                if self._login is login:
                    self._login = None
