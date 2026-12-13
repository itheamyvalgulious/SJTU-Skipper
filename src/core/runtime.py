"""Connect the event bus, scheduler, central DB, auth, quota, services, and plugin dependency graph."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from config import AppConfig

from .agent_types import IPCMethod
from .auth import (
    AuthService,
    CanvasVerifier,
    EmailSender,
    SecretBox,
    SmtpConfig,
    build_smtp_sender,
    resolve_master_key,
)
from .context import get_current_user_id
from .db import CentralDB
from .events import Clock, EventBus
from .meta import MetaRegistry
from .plugin import Plugin, PluginContext, PluginManager, resolve_plugin_spec
from .quota import QuotaService
from .services import ServiceRegistry

logger = logging.getLogger("lecture_agent.runtime")


class LLMProxy:
    """Resolve the shared OMP runtime after plugin registration."""

    def __init__(self, services: ServiceRegistry) -> None:
        self._services = services

    def _service(self) -> Any:
        service = self._services.get("llm")
        if service is None:
            raise RuntimeError(
                "LLM service is not registered; load the 'llm' plugin or inject a fake"
            )
        return service

    def register_role(
        self, owner: str, role: str, title: str, *, input: tuple[str, ...] = ("text",)
    ) -> None:
        self._service().register_role(owner, role, title, input=input)

    def unregister_roles(self, owner: str) -> None:
        service = self._services.get("llm")
        if service is not None:
            service.unregister_roles(owner)

    def list_roles(self) -> list[dict[str, Any]]:
        return self._service().list_roles()

    def call(self, method: IPCMethod, **params: Any) -> dict[str, Any]:
        return self._service().call(method, **params)

    def stream(self, method: IPCMethod, **params: Any):
        return self._service().stream(method, **params)

    def cancel(self, session_id: str):
        return self._service().cancel(session_id)

    def set_callback_handler(
        self, handler: Callable[[dict[str, Any]], Any] | None
    ) -> None:
        self._service().set_callback_handler(handler)

    @property
    def _handles_quota(self) -> bool:
        return bool(getattr(self._services.get("llm"), "_handles_quota", False))

    def close(self) -> None:
        service = self._services.get("llm")
        if service is not None:
            closer = getattr(service, "close", None)
            if callable(closer):
                closer()


class Runtime:
    def __init__(
        self,
        *,
        config: AppConfig,
        bus: EventBus,
        clock: Clock,
        meta: MetaRegistry,
        services: ServiceRegistry,
        llm: LLMProxy,
        plugins: PluginManager,
        scheduler: Any,
        central_db: CentralDB,
        quota: QuotaService,
        auth: AuthService | None = None,
    ) -> None:
        self.config = config
        self.bus = bus
        self.clock = clock
        self.meta = meta
        self.services = services
        self.llm = llm
        self.plugins = plugins
        self.scheduler = scheduler
        self.central_db = central_db
        self.quota = quota
        self.auth = auth
        self._lock = threading.RLock()
        self._started = False
        self._db_closed = False

    @property
    def data_dir(self) -> Path:
        return self.config.data_dir

    @property
    def started(self) -> bool:
        return self._started

    def _default_email_sender(self) -> EmailSender:
        return build_smtp_sender(
            SmtpConfig(
                host=self.config.smtp_host,
                port=self.config.smtp_port,
                username=self.config.smtp_user,
                password=self.config.smtp_password,
                from_addr=self.config.smtp_from,
                use_ssl=self.config.smtp_use_ssl,
                dev_mode=self.config.email_dev_mode,
            )
        )

    def require_auth(
        self,
        *,
        verifier: CanvasVerifier | None = None,
        email_sender: EmailSender | None = None,
    ) -> AuthService:
        """Enforce master key presence at server startup and return :class:`AuthService`."""
        with self._lock:
            if self.auth is None:
                key = resolve_master_key(self.config.master_key or None, required=True)
                self.config.master_key = key
                self.auth = AuthService(
                    self.central_db,
                    SecretBox(key),
                    verifier=verifier,
                    session_ttl_seconds=self.config.session_ttl_seconds,
                    initial_stt_credits=self.config.initial_stt_credits,
                    initial_llm_credits=self.config.initial_llm_credits,
                    default_canvas_base_url=self.config.canvas_base_url,
                    email_sender=email_sender or self._default_email_sender(),
                )
                self.services.register("auth", self.auth, plugin_id="<injected>")
            else:
                if verifier is not None:
                    self.auth.set_verifier(verifier)
                if email_sender is not None:
                    self.auth.set_email_sender(email_sender)
            return self.auth

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self.bus.start()
            self.clock.start()
            try:
                order = self.plugins.load()
                from .scheduler import PoolDefinition

                for pool in self.scheduler.list_pools():
                    self.scheduler._on_pool_registered(
                        PoolDefinition.model_validate(pool)
                    )
                self.scheduler.start()
            except Exception:
                self.scheduler.stop()
                self.clock.stop()
                self.bus.stop()
                raise
            self._started = True
            logger.info("runtime started; plugin order: %s", " -> ".join(order))

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                if not self._db_closed:
                    self.central_db.close()
                    self._db_closed = True
                return
            logger.info("runtime stopping")
            self.scheduler.stop()
            self.plugins.teardown()
            self.clock.stop()
            self.llm.close()
            self.bus.stop()
            if not self._db_closed:
                self.central_db.close()
                self._db_closed = True
            self._started = False

    def add_plugin(self, plugin: Plugin | type[Plugin] | str) -> Plugin:
        if self._started:
            return self.plugins.load_plugin(plugin)
        if isinstance(plugin, str):
            resolved, origin = resolve_plugin_spec(plugin)
            self.plugins.register(resolved, origin=origin)
            return resolved
        registered = plugin() if isinstance(plugin, type) else plugin
        self.plugins.register(registered)
        return registered

    def load_plugin(self, plugin_or_spec: Plugin | type[Plugin] | str) -> Plugin:
        if not self._started:
            return self.add_plugin(plugin_or_spec)
        return self.plugins.load_plugin(plugin_or_spec)

    def unload_plugin(self, plugin_id: str, *, cascade: bool = False) -> list[str]:
        return self.plugins.unload(plugin_id, cascade=cascade)

    def reload_plugin(self, plugin_id: str) -> Plugin:
        return self.plugins.reload(plugin_id)

    def status(self) -> dict[str, Any]:
        return {
            "runtime": {
                "started": self._started,
                "data_dir": str(self.data_dir),
                "plugin_order": self.plugins.order,
                "plugins_loaded": self.plugins.loaded,
                "services": self.services.snapshot(),
            },
            "scheduler": self.scheduler.snapshot().model_dump(),
        }


def build_runtime(
    config: AppConfig,
    *,
    plugins: Iterable[Plugin | type[Plugin]] | None = None,
    llm: Any | None = None,
    clock_interval: float = 1.0,
    canvas_verifier: CanvasVerifier | None = None,
    email_sender: EmailSender | None = None,
) -> Runtime:
    config.resolve()
    config.ensure_dirs()
    services = ServiceRegistry()
    if llm is not None:
        services.register("llm", llm, plugin_id="<injected>")
    llm_proxy = LLMProxy(services)
    bus = EventBus()
    meta = MetaRegistry()

    central_db = CentralDB(config.central_db_path)
    quota = QuotaService(
        central_db,
        on_change=lambda uid, balances: bus.emit(
            "quota.updated", user_id=uid, credits=balances
        ),
    )
    services.register("config", config, plugin_id="<injected>")
    services.register("central_db", central_db, plugin_id="<injected>")
    services.register("quota", quota, plugin_id="<injected>")

    auth: AuthService | None = None
    raw_key = resolve_master_key(config.master_key or None, required=False)
    if raw_key:
        config.master_key = raw_key
        default_sender = email_sender or build_smtp_sender(
            SmtpConfig(
                host=config.smtp_host,
                port=config.smtp_port,
                username=config.smtp_user,
                password=config.smtp_password,
                from_addr=config.smtp_from,
                use_ssl=config.smtp_use_ssl,
                dev_mode=config.email_dev_mode,
            )
        )
        auth = AuthService(
            central_db,
            SecretBox(raw_key),
            verifier=canvas_verifier,
            session_ttl_seconds=config.session_ttl_seconds,
            initial_stt_credits=config.initial_stt_credits,
            initial_llm_credits=config.initial_llm_credits,
            default_canvas_base_url=config.canvas_base_url,
            email_sender=default_sender,
        )
        services.register("auth", auth, plugin_id="<injected>")

    def _runtime_meta() -> dict[str, Any]:
        now = datetime.now().astimezone()
        return {
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "timezone": now.tzname() or "",
            "app": "sjtu-skipper",
        }

    meta.register("runtime", _runtime_meta, plugin_id="runtime")

    from .scheduler import SchedulerEngine

    def on_state_change(snapshot: Any) -> None:
        bus.emit("scheduler.updated", state=snapshot.model_dump())

    def on_error(message: str, user_id: str | None = None) -> None:
        payload: dict[str, Any] = {"level": "error", "message": message}
        uid = user_id or get_current_user_id(default=None)
        if uid:
            payload["user_id"] = uid
        bus.emit("toast", **payload)

    scheduler = SchedulerEngine(
        config.data_dir,
        on_state_change=on_state_change,
        on_progress=lambda update: bus.emit(
            "scheduler.progress", **update.model_dump(exclude_none=True)
        ),
        on_error=on_error,
    )

    def register_pool_setting(definition):
        from .settings_spec import SettingsSpec, SettingType

        settings = services.get("settings")
        if settings is None:
            return
        key = f"pool.{definition.id}"
        settings.register(
            SettingsSpec(
                key=key,
                label=definition.title,
                type=SettingType.INT,
                default=definition.default_limit,
                group="任务配额",
            ),
            plugin_id=definition.owner,
        )
        scheduler.set_pool_limit(definition.id, int(settings.get(key)))

    scheduler._on_pool_registered = register_pool_setting

    def unregister_pool_setting(pool_id):
        settings = services.get("settings")
        if settings is not None:
            settings.unregister(f"pool.{pool_id}")

    scheduler._on_pool_unregistered = unregister_pool_setting

    def update_pool(event):
        key = event.get("key", "")
        uid = event.get("user_id") or get_current_user_id(default=None)
        if key.startswith("pool."):
            scheduler.set_pool_limit(key.removeprefix("pool."), int(event.get("new")))
        if uid:
            bus.emit("settings.updated", user_id=uid)
        else:
            bus.emit("settings.updated")

    bus.on("settings.changed", update_pool, plugin_id="runtime")

    def context_factory(plugin_id: str) -> PluginContext:
        return PluginContext(
            plugin_id=plugin_id,
            data_dir=config.data_dir,
            events=bus,
            llm=llm_proxy,
            services=services,
            meta=meta,
            logger=logging.getLogger(f"lecture_agent.plugin.{plugin_id}"),
            scheduler=scheduler,
        )

    manager = PluginManager(
        bus=bus,
        services=services,
        meta=meta,
        context_factory=context_factory,
        scheduler=scheduler,
    )
    runtime = Runtime(
        config=config,
        bus=bus,
        clock=Clock(bus, interval=clock_interval),
        meta=meta,
        services=services,
        llm=llm_proxy,
        plugins=manager,
        scheduler=scheduler,
        central_db=central_db,
        quota=quota,
        auth=auth,
    )
    scheduler.runtime = runtime
    if plugins:
        manager.register_all(plugins)
    for spec in config.plugins:
        try:
            loaded, origin = resolve_plugin_spec(spec)
            manager.register(loaded, origin=origin)
        except Exception:
            logger.exception("cannot register external plugin spec %r", spec)
    return runtime
