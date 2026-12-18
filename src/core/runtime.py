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
    SmtpConfig,
    build_smtp_sender,
)
from .context import get_current_user_id
from .db import CentralDB
from .events import Clock, EventBus
from .meta import MetaRegistry
from .permissions import PermissionService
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
        self,
        owner: str,
        role: str,
        title: str,
        *,
        input: tuple[str, ...] = ("text",),
        default_selector: str | None = None,
    ) -> None:
        self._service().register_role(
            owner, role, title, input=input, default_selector=default_selector
        )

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
        auth: AuthService,
        permissions: PermissionService,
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
        self.permissions = permissions
        self._lock = threading.RLock()
        self._started = False
        self._db_closed = False

    @property
    def data_dir(self) -> Path:
        return self.config.data_dir

    @property
    def started(self) -> bool:
        return self._started

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            if self._db_closed:
                raise RuntimeError("Cannot start a closed runtime")
            if self.clock.ident is not None:
                self.clock = Clock(self.bus, interval=self.clock.interval)
            self.bus.start()
            try:
                self.clock.start()
                order = self.plugins.load()
                from .scheduler import PoolDefinition

                for pool in self.scheduler.list_pools():
                    self.scheduler._on_pool_registered(
                        PoolDefinition.model_validate(pool)
                    )
                self.scheduler.start()
            except Exception:
                self.scheduler.stop()
                self.plugins.teardown()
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
            self.clock.stop()
            try:
                self.scheduler.stop()
            finally:
                try:
                    self.plugins.teardown()
                    self.llm.close()
                finally:
                    self.bus.stop()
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
        return self.add_plugin(plugin_or_spec)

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
            "scheduler": self.scheduler.global_snapshot().model_dump(),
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
    services.register("central_db", central_db, plugin_id="<injected>")
    services.register("quota", quota, plugin_id="<injected>")
    services.register("app_config", config, plugin_id="<injected>")

    default_sender = email_sender or build_smtp_sender(
        SmtpConfig(
            host=config.smtp_host,
            port=config.smtp_port,
            username=config.smtp_user,
            password=config.smtp_password,
            from_addr=config.smtp_from,
            from_name=config.smtp_from_name,
            use_ssl=config.smtp_use_ssl,
            dev_mode=config.email_dev_mode,
        )
    )
    permissions = PermissionService(config, central_db, bus)
    auth = AuthService(
        central_db,
        permissions=permissions,
        verifier=canvas_verifier,
        session_ttl_seconds=config.session_ttl_seconds,
        initial_stt_credits=config.initial_stt_credits,
        initial_llm_credits=config.initial_llm_credits,
        default_canvas_base_url=config.canvas_base_url,
        email_sender=default_sender,
        email_subject=config.email_subject,
        email_code_ttl_seconds=config.email_code_ttl_seconds,
        email_resend_cooldown_seconds=config.email_resend_cooldown_seconds,
        email_max_attempts=config.email_max_attempts,
        token_key_path=config.session_key_path,
    )
    services.register("auth", auth, plugin_id="<injected>")

    def _runtime_meta() -> dict[str, Any]:
        now = datetime.now().astimezone()
        return {
            "datetime": now.isoformat(timespec="seconds"),
            "date": {"year": now.year, "month": now.month, "day": now.day},
            "time": now.strftime("%H:%M:%S"),
            "timezone": now.tzinfo.key
            if getattr(now.tzinfo, "key", None)
            else (now.tzname() or ""),
            "app": "sjtu-skipper",
        }

    meta.register("runtime", _runtime_meta, plugin_id="runtime")

    from .scheduler import SchedulerEngine

    def on_state_change(snapshot: Any) -> None:
        bus.emit("scheduler.updated", state=snapshot.model_dump())

    def on_error(message: str, user_id: str) -> None:
        bus.emit("toast", level="error", message=message, user_id=user_id)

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
                scope="server",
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
        uid = event.get("user_id") or get_current_user_id()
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
        permissions=permissions,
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
        permissions=permissions,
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
