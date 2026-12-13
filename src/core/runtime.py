"""Connect the event bus, scheduler, services, and plugin dependency graph."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from config import AppConfig

from .agent_types import IPCMethod
from .events import Clock, EventBus
from .meta import MetaRegistry
from .plugin import Plugin, PluginContext, PluginManager, resolve_plugin_spec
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
    ) -> None:
        self.config = config
        self.bus = bus
        self.clock = clock
        self.meta = meta
        self.services = services
        self.llm = llm
        self.plugins = plugins
        self.scheduler = scheduler
        self._lock = threading.RLock()
        self._started = False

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
                return
            logger.info("runtime stopping")
            self.scheduler.stop()
            self.plugins.teardown()
            self.clock.stop()
            self.llm.close()
            self.bus.stop()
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
            "scheduler": self.scheduler.snapshot().model_dump(),
        }


def build_runtime(
    config: AppConfig,
    *,
    plugins: Iterable[Plugin | type[Plugin]] | None = None,
    llm: Any | None = None,
    clock_interval: float = 1.0,
) -> Runtime:
    config.ensure_dirs()
    services = ServiceRegistry()
    if llm is not None:
        services.register("llm", llm, plugin_id="<injected>")
    llm_proxy = LLMProxy(services)
    bus = EventBus()
    meta = MetaRegistry()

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

    scheduler = SchedulerEngine(
        config.data_dir,
        on_state_change=on_state_change,
        on_progress=lambda update: bus.emit(
            "scheduler.progress", **update.model_dump(exclude_none=True)
        ),
        on_error=lambda message: bus.emit("toast", level="error", message=message),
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
        if key.startswith("pool."):
            scheduler.set_pool_limit(key.removeprefix("pool."), int(event.get("new")))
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
