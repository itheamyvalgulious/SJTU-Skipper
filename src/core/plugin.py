"""Plugin protocol, scoped context and DAG loader."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import logging
import sys
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import Any

from .context import (
    get_current_user_id,
    user_classes_dir,
    user_courses_dir,
    user_root_dir,
)
from .events import EventBus
from .meta import MetaRegistry
from .permissions import PermissionService, PermissionSpec
from .scheduler import PhaseWorkspace, Scope
from .scheduler.engine import _factory_owner
from .services import ServiceRegistry
from .workspace import checked_path


class PluginError(RuntimeError):
    """Raised when a plugin cannot be loaded or its DAG is invalid."""


class Plugin:
    """Base class for behavior and low-level plugins.

    ``requires`` lists plugin ids, not service names.  The manager loads
    dependencies first and detects cycles.  ``optional_requires`` are soft
    edges: they are ordered before the plugin when present, but a missing
    optional dependency is not an error.  ``provides`` declares the services
    the plugin publishes through :meth:`PluginContext.register_service`.
    """

    id: str = ""
    requires: tuple[str, ...] = ()
    optional_requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    permissions: tuple[PermissionSpec, ...] = ()

    def setup(self, ctx: PluginContext) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def teardown(self) -> None:  # pragma: no cover - optional
        pass


# Scoped registries share manager state and attach plugin ownership for teardown.


def _check_owner(owner: str, requested: str | None) -> None:
    if requested and requested != owner:
        raise PluginError(f"Plugin {owner!r} cannot act for {requested!r}")


class _ScopedEvents(EventBus):
    __slots__ = ("_scope_plugin_id",)

    def __init__(self, target: EventBus, plugin_id: str) -> None:
        self.__dict__ = target.__dict__
        self._scope_plugin_id = plugin_id

    def on(
        self,
        event_type: Any,
        handler: Any,
        *,
        plugin_id: str = "",
        priority: int = 0,
        once: bool = False,
    ) -> Any:
        _check_owner(self._scope_plugin_id, plugin_id)
        return super().on(
            event_type,
            handler,
            plugin_id=plugin_id or self._scope_plugin_id,
            priority=priority,
            once=once,
        )

    def remove_plugin(self, plugin_id: str) -> None:
        _check_owner(self._scope_plugin_id, plugin_id)
        super().remove_plugin(self._scope_plugin_id)


class _ScopedMeta(MetaRegistry):
    __slots__ = ("_scope_plugin_id",)

    def __init__(self, target: MetaRegistry, plugin_id: str) -> None:
        self.__dict__ = target.__dict__
        self._scope_plugin_id = plugin_id

    def register(self, name: str, provider: Any, *, plugin_id: str = "") -> None:
        _check_owner(self._scope_plugin_id, plugin_id)
        super().register(name, provider, plugin_id=self._scope_plugin_id)

    def unregister(self, name: str, *, plugin_id: str | None = None) -> None:
        _check_owner(self._scope_plugin_id, plugin_id)
        super().unregister(name, plugin_id=self._scope_plugin_id)

    def remove_plugin(self, plugin_id: str) -> None:
        _check_owner(self._scope_plugin_id, plugin_id)
        super().remove_plugin(self._scope_plugin_id)


class _ScopedServices(ServiceRegistry):
    __slots__ = ("_scope_ctx",)

    def __init__(self, target: ServiceRegistry, ctx: PluginContext) -> None:
        self.__dict__ = target.__dict__
        self._scope_ctx = ctx

    def get(self, name: str) -> Any | None:
        with self._lock:
            self._scope_ctx._check_access(name)
            return super().get(name)

    def register(self, name: str, obj: Any, *, plugin_id: str = "") -> None:
        _check_owner(self._scope_ctx.plugin_id, plugin_id)
        self._scope_ctx.register_service(name, obj)

    def unregister(self, name: str, *, plugin_id: str | None = None) -> None:
        _check_owner(self._scope_ctx.plugin_id, plugin_id)
        super().unregister(name, plugin_id=self._scope_ctx.plugin_id)

    def remove_plugin(self, plugin_id: str) -> list[str]:
        _check_owner(self._scope_ctx.plugin_id, plugin_id)
        return super().remove_plugin(self._scope_ctx.plugin_id)


def _scoped_events(bus: Any, plugin_id: str) -> Any:
    if not plugin_id or bus is None:
        return bus
    if isinstance(bus, EventBus):
        return _ScopedEvents(bus, plugin_id)
    return bus


def _scoped_meta(meta: Any, plugin_id: str) -> Any:
    if not plugin_id or meta is None:
        return meta
    if isinstance(meta, MetaRegistry):
        return _ScopedMeta(meta, plugin_id)
    return meta


@dataclass(slots=True)
class PluginContext:
    plugin_id: str
    data_dir: Path
    events: EventBus
    llm: Any
    services: ServiceRegistry
    meta: MetaRegistry
    logger: logging.Logger
    scheduler: Any = None
    # None disables dependency checks for manually created contexts.
    allowed_dependencies: set[str] | None = None
    declared_provides: tuple[str, ...] = field(default_factory=tuple)
    permissions: PermissionService | None = None

    def can(self, permission: str) -> bool:
        uid = get_current_user_id()
        if uid is None or self.permissions is None:
            return False
        return self.permissions.can(uid, permission)

    def require_permission(self, permission: str) -> None:
        if not self.can(permission):
            raise PermissionError(permission)

    def __post_init__(self) -> None:
        self.events = _scoped_events(self.events, self.plugin_id)
        self.meta = _scoped_meta(self.meta, self.plugin_id)
        if self.plugin_id and isinstance(self.services, ServiceRegistry):
            self.services = _ScopedServices(self.services, self)

    def _check_access(self, name: str) -> None:
        allowed = self.allowed_dependencies
        if allowed is None:
            return
        owner = self.services.owner(name)
        if not owner or owner in ("<injected>", self.plugin_id):
            return
        if owner in allowed:
            return
        raise PluginError(
            f"Plugin '{self.plugin_id}' cannot access service '{name}' owned by "
            f"'{owner}' without declaring it in requires or optional_requires"
        )

    def service(self, name: str) -> Any | None:
        return self.services.get(name)

    def require(self, name: str) -> Any:
        return self.services.require(name)

    def register_service(self, name: str, obj: Any) -> None:
        declared = tuple(self.declared_provides)
        if declared and name not in declared:
            raise PluginError(
                f"Plugin '{self.plugin_id}' declared provides={declared!r} but tried "
                f"to register service {name!r}"
            )
        if declared and isinstance(obj, Plugin):
            raise PluginError(
                "Plugin must register a narrow service facade, not the Plugin instance itself"
            )
        ServiceRegistry.register(self.services, name, obj, plugin_id=self.plugin_id)

    def log(self, level: int, message: str, **fields: Any) -> None:
        extra = " ".join(f"{k}={v!r}" for k, v in fields.items())
        self.logger.log(level, f"{message} {extra}".rstrip())

    def user_dir(self, user_id: str | None = None) -> Path:
        path = checked_path(self.data_dir, user_root_dir(self.data_dir, user_id))
        path.mkdir(parents=True, exist_ok=True)
        return path

    def class_dir(self, class_id: str, *, user_id: str | None = None) -> Path:
        path = checked_path(
            self.data_dir,
            user_classes_dir(self.data_dir, user_id) / Scope(id=class_id).id,
        )
        path.mkdir(parents=True, exist_ok=True)
        return path

    def course_dir(self, course_id: str, *, user_id: str | None = None) -> Path:
        path = checked_path(
            self.data_dir,
            user_courses_dir(self.data_dir, user_id) / Scope(id=course_id).id,
        )
        path.mkdir(parents=True, exist_ok=True)
        return path

    def phase_dir(
        self,
        class_id: str,
        phase: str,
        *,
        scope_kind: str = "class",
        user_id: str | None = None,
    ) -> Path:
        scope = Scope.model_validate({"kind": scope_kind, "id": class_id})
        workspace = PhaseWorkspace(self.data_dir, scope, phase, user_id=user_id)
        path = checked_path(self.data_dir, workspace.workspace_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path


ContextFactory = Callable[[str], PluginContext]


def _plugin_classes(module: Any) -> list[type[Plugin]]:
    """Plugin subclasses visible in *module* (preferring its own definitions)."""

    classes = [
        obj
        for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, Plugin) and obj is not Plugin
    ]
    own = [cls for cls in classes if getattr(cls, "__module__", "") == module.__name__]
    return own or classes


def _instantiate(klass: type[Plugin], where: str) -> Plugin:
    try:
        plugin = klass()
    except Exception as exc:
        raise PluginError(f"cannot instantiate plugin class {where}: {exc}") from exc
    if not isinstance(plugin, Plugin):
        raise PluginError(f"{where} did not produce a Plugin instance")
    if not plugin.id:
        raise PluginError(f"plugin {where} has no id")
    return plugin


def _module_from_file(path: Path) -> Any:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise PluginError(f"plugin file not found: {resolved}")
    digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:12]
    module_name = f"_lecture_agent_ext_{digest}"
    # A file module is always executed afresh: that *is* the hot reload, and
    # ``importlib.reload`` cannot re-find a module created from a bare path.
    spec = importlib.util.spec_from_file_location(module_name, resolved)
    if spec is None or spec.loader is None:
        raise PluginError(f"cannot load plugin file {resolved}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        # A same-size edit can retain the bytecode cache timestamp.
        code = compile(resolved.read_bytes(), str(resolved), "exec", dont_inherit=True)
        exec(code, vars(module))  # noqa: S102 - Load the selected Python plugin from source.
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise PluginError(f"importing plugin file {resolved} failed: {exc}") from exc
    return module


def resolve_plugin_spec(
    spec: Plugin | type[Plugin] | str,
    *,
    reload_module: bool = False,
) -> tuple[Plugin, str | None]:
    """Turn a plugin instance/class/module spec/path into ``(plugin, origin)``.

    ``origin`` is the string the plugin was resolved from, so the manager can
    reload it later; instances and classes have no reloadable origin.
    """

    if isinstance(spec, Plugin):
        return spec, None
    if isinstance(spec, type) and issubclass(spec, Plugin):
        return _instantiate(spec, spec.__name__), None
    text = spec.strip() if isinstance(spec, str) else ""
    if not text:
        raise PluginError(f"{spec!r} is not a plugin spec")

    head, _, attr = text.partition(":")
    candidate = Path(head).expanduser()
    looks_like_path = (
        candidate.suffix == ".py" or "/" in head or "\\" in head or candidate.is_file()
    )

    if looks_like_path:
        module = _module_from_file(candidate)
    else:
        try:
            module = importlib.import_module(head)
        except ImportError as exc:
            raise PluginError(f"cannot import plugin module {head!r}: {exc}") from exc
        if reload_module:
            module = importlib.reload(module)
    if attr:
        klass = getattr(module, attr, None)
        if not (isinstance(klass, type) and issubclass(klass, Plugin)):
            raise PluginError(f"{text!r}: {attr!r} is not a Plugin subclass")
        return _instantiate(klass, text), text
    classes = _plugin_classes(module)
    if len(classes) != 1:
        source = repr(text) if looks_like_path else f"module {head!r}"
        if not classes:
            raise PluginError(f"{source} defines no Plugin subclass")
        names = ", ".join(cls.__name__ for cls in classes)
        hint = "file.py:Class" if looks_like_path else "module:Class"
        raise PluginError(
            f"{source} defines several Plugin classes ({names}); use {hint!r}"
        )
    return _instantiate(classes[0], text if looks_like_path else head), text


def _lifecycle_operation(method):
    """Serialize changes to the graph without blocking registry reads during setup."""

    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._lifecycle:
            return method(self, *args, **kwargs)

    return invoke


class PluginManager:
    """Topologically loads plugins declared with ``requires``."""

    def __init__(
        self,
        *,
        bus: EventBus,
        services: ServiceRegistry,
        meta: MetaRegistry,
        context_factory: ContextFactory,
        scheduler: Any = None,
        permissions: PermissionService | None = None,
    ) -> None:
        self._bus = bus
        self._services = services
        self._meta = meta
        self._context_factory = context_factory
        self._scheduler = scheduler
        self._permissions = (
            permissions if permissions is not None else PermissionService()
        )
        self._plugins: dict[str, Plugin] = {}
        self._origins: dict[str, str] = {}
        self._order: list[str] = []
        self._loaded: list[str] = []
        self._lock = threading.RLock()
        self._lifecycle = threading.RLock()

    @_lifecycle_operation
    def register(
        self,
        plugin: Plugin | type[Plugin],
        *,
        origin: str | None = None,
    ) -> None:
        if isinstance(plugin, type):
            plugin = plugin()
        if not isinstance(plugin, Plugin):
            raise PluginError(f"{plugin!r} is not a Plugin")
        if not plugin.id or plugin.id == "<injected>":
            raise PluginError(f"Invalid plugin id: {plugin.id!r}")
        with self._lock:
            if plugin.id in self._plugins:
                raise PluginError(f"duplicate plugin id {plugin.id!r}")
            self._plugins[plugin.id] = plugin
            if origin:
                self._origins[plugin.id] = origin

    def register_all(self, plugins: Iterable[Plugin | type[Plugin]]) -> None:
        for plugin in plugins:
            self.register(plugin)

    def _make_context(self, plugin: Plugin) -> PluginContext:
        ctx = self._context_factory(plugin.id)
        ctx.permissions = self._permissions
        if ctx.allowed_dependencies is None:
            ctx.allowed_dependencies = {
                plugin.id,
                *plugin.requires,
                *plugin.optional_requires,
            }
        if not ctx.declared_provides:
            ctx.declared_provides = tuple(plugin.provides)
        return ctx

    def _setup(self, plugin: Plugin) -> None:
        ctx = self._make_context(plugin)
        self._permissions.register(plugin.id, plugin.permissions)
        token = _factory_owner.set(plugin.id)
        try:
            plugin.setup(ctx)
        finally:
            _factory_owner.reset(token)
        missing = [
            name for name in plugin.provides if self._services.owner(name) != plugin.id
        ]
        if missing:
            raise PluginError(f"Plugin {plugin.id!r} did not register {missing!r}")

    @staticmethod
    def _predecessors(plugin: Plugin, plugins: dict[str, Plugin]) -> list[str]:
        """Hard dependencies plus *registered* optional ones."""

        deps = list(plugin.requires)
        for dep in plugin.optional_requires:
            if dep in plugins and dep not in deps and dep != plugin.id:
                deps.append(dep)
        return deps

    def _sort(self, *, added: str | None = None) -> list[str]:
        plugins = self._plugins
        state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
        order: list[str] = []
        stack: list[str] = []

        def visit(pid: str) -> None:
            status = state.get(pid, 0)
            if status == 2:
                return
            if status == 1:
                cycle = " -> ".join(stack[stack.index(pid) :] + [pid])
                raise PluginError(f"plugin dependency cycle: {cycle}")
            state[pid] = 1
            stack.append(pid)
            if added is None:
                plugin = plugins[pid]
                for dep in plugin.requires:
                    if dep not in plugins:
                        raise PluginError(
                            f"plugin {pid!r} requires missing plugin {dep!r}"
                        )
            else:
                plugin = plugins.get(pid)
            if plugin is not None:
                for dep in self._predecessors(plugin, plugins):
                    visit(dep)
                if added is None:
                    order.append(pid)
            stack.pop()
            state[pid] = 2

        if added is None:
            for pid in sorted(plugins):
                visit(pid)
        else:
            # Hot loading checks only the affected graph, not unrelated registrations.
            visit(added)
            for other, plugin in plugins.items():
                if other != added and added in self._predecessors(plugin, plugins):
                    visit(other)
        return order

    @property
    def order(self) -> list[str]:
        with self._lock:
            return list(self._order)

    @property
    def loaded(self) -> list[str]:
        with self._lock:
            return list(self._loaded)

    def get(self, plugin_id: str) -> Plugin | None:
        with self._lock:
            return self._plugins.get(plugin_id)

    def origin(self, plugin_id: str) -> str | None:
        with self._lock:
            return self._origins.get(plugin_id)

    @_lifecycle_operation
    def load(self) -> list[str]:
        with self._lock:
            order = self._sort()
            self._order = order
        for pid in order:
            if pid in self._loaded:
                continue
            plugin = self._plugins[pid]
            try:
                self._setup(plugin)
            except Exception as exc:
                try:
                    plugin.teardown()
                except Exception:
                    logging.getLogger("lecture_agent.plugins").exception(
                        "plugin %s teardown after setup failure failed", pid
                    )
                self._cleanup_plugin(pid)
                self.teardown()
                raise PluginError(f"plugin {pid!r} setup failed: {exc}") from exc
            with self._lock:
                self._loaded.append(pid)
        return list(order)

    @_lifecycle_operation
    def load_plugin(self, plugin_or_spec: Plugin | type[Plugin] | str) -> Plugin:
        """Register and load one plugin while the runtime is already running."""

        plugin, origin = resolve_plugin_spec(plugin_or_spec)
        pid = plugin.id
        if not pid or pid == "<injected>":
            raise PluginError(f"Invalid plugin id: {pid!r}")
        with self._lock:
            existing = self._plugins.get(pid)
            if existing is not None:
                if existing is not plugin:
                    raise PluginError(f"duplicate plugin id {pid!r}")
                if pid in self._loaded:
                    return existing
            else:
                self._plugins[pid] = plugin
                if origin:
                    self._origins[pid] = origin

        def _rollback() -> None:
            if existing is None:
                with self._lock:
                    self._plugins.pop(pid, None)
                    self._origins.pop(pid, None)

        with self._lock:
            loaded = set(self._loaded)
            missing = [dep for dep in plugin.requires if dep not in loaded]
        if missing:
            _rollback()
            raise PluginError(
                f"plugin {pid!r} requires plugins that are not loaded: {missing}"
            )
        try:
            self._sort(added=pid)
        except PluginError:
            _rollback()
            raise

        try:
            self._setup(plugin)
        except Exception as exc:
            try:
                plugin.teardown()
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "plugin %s teardown after setup failure failed", pid
                )
            self._cleanup_plugin(pid)
            _rollback()
            raise PluginError(f"plugin {pid!r} setup failed: {exc}") from exc

        with self._lock:
            if pid not in self._loaded:
                self._loaded.append(pid)
            try:
                self._order = self._sort()
            except PluginError:
                pass
        return plugin

    @_lifecycle_operation
    def unload(self, plugin_id: str, *, cascade: bool = False) -> list[str]:
        """Unload a loaded plugin (optionally with its hard dependents)."""

        with self._lock:
            if plugin_id not in self._plugins:
                return []
            dependents = [
                pid
                for pid in self._loaded
                if pid != plugin_id and plugin_id in self._plugins[pid].requires
            ]
            order = list(self._order)
        if dependents:
            if not cascade:
                raise PluginError(
                    f"cannot unload plugin '{plugin_id}': required by {dependents}"
                )
            # Reverse topological order: dependents before their dependency.
            dependents.sort(
                key=lambda pid: order.index(pid) if pid in order else 0, reverse=True
            )

        removed: list[str] = []
        for pid in dependents:
            removed.extend(self.unload(pid, cascade=True))

        plugin = self._plugins.get(plugin_id)
        if plugin is not None and plugin_id in self._loaded:
            try:
                plugin.teardown()
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "plugin %s teardown failed", plugin_id
                )
            self._cleanup_plugin(plugin_id)
        with self._lock:
            self._plugins.pop(plugin_id, None)
            self._origins.pop(plugin_id, None)
            self._loaded = [pid for pid in self._loaded if pid != plugin_id]
            try:
                self._order = self._sort()
            except PluginError:
                self._order = [pid for pid in self._order if pid != plugin_id]
        removed.append(plugin_id)
        return removed

    @_lifecycle_operation
    def reload(self, plugin_id: str) -> Plugin:
        """Hot-reload one plugin from the spec it was resolved from."""

        with self._lock:
            plugin = self._plugins.get(plugin_id)
            if plugin is None:
                raise PluginError(f"unknown plugin '{plugin_id}'")
            origin = self._origins.get(plugin_id)
            if not origin:
                raise PluginError(
                    f"plugin '{plugin_id}' was registered programmatically and "
                    "cannot be reloaded"
                )
            replacement, _ = resolve_plugin_spec(origin, reload_module=True)
            if replacement.id != plugin_id:
                raise PluginError(f"Reload changed the id of plugin {plugin_id!r}")
            affected = {plugin_id}
            saved = [(plugin, origin)]
            for pid in self._loaded:
                dependent = self._plugins[pid]
                if pid not in affected and affected.intersection(dependent.requires):
                    affected.add(pid)
                    saved.append((dependent, self._origins.get(pid)))

        def restore(provider: Plugin) -> None:
            for original, source in saved:
                item = provider if original is plugin else original
                self.register(item, origin=source)
                self.load_plugin(item)

        self.unload(plugin_id, cascade=True)
        try:
            restore(replacement)
        except Exception:
            for item, _ in reversed(saved):
                self.unload(item.id, cascade=True)
            restore(plugin)
            raise
        return replacement

    def _cleanup_plugin(self, pid: str) -> None:
        self._permissions.unregister(pid)
        if self._scheduler is not None:
            self._scheduler.unregister_phase_factories(pid)
            try:
                self._scheduler.unregister_pools(pid)
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "Pool cleanup failed for plugin %s", pid
                )
        self._bus.remove_plugin(pid)
        self._meta.remove_plugin(pid)
        agent = self._services.get("agent")
        drop_extensions = getattr(agent, "unregister_extensions", None)
        if callable(drop_extensions):
            try:
                drop_extensions(pid)
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "agent extension cleanup failed for plugin %s", pid
                )
        llm = self._services.get("llm")
        drop_roles = getattr(llm, "unregister_roles", None)
        if callable(drop_roles) and self._services.owner("llm") != pid:
            try:
                drop_roles(pid)
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "role cleanup failed for plugin %s", pid
                )
        self._services.remove_plugin(pid)
        settings = self._services.get("settings")
        unregister = getattr(settings, "unregister", None)
        if callable(unregister):
            try:
                unregister(plugin_id=pid)
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "settings cleanup failed for plugin %s", pid
                )

    @_lifecycle_operation
    def teardown(self) -> None:
        with self._lock:
            loaded = list(reversed(self._loaded))
            self._loaded = []
        for pid in loaded:
            plugin = self._plugins.get(pid)
            if plugin is None:
                continue
            try:
                plugin.teardown()
            except Exception:
                logging.getLogger("lecture_agent.plugins").exception(
                    "plugin %s teardown failed", pid
                )
            self._cleanup_plugin(pid)
