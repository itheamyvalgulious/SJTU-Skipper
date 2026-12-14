from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from config import AppConfig
from core.context import user_context
from core.events import EventBus
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext, PluginError
from core.runtime import build_runtime
from core.services import ServiceError, ServiceRegistry


class ScopedPlugin(Plugin):
    id = "scoped"
    provides = ("scoped",)

    def setup(self, ctx):
        ctx.register_service("scoped", object())
        ctx.events.on("scoped.event", lambda event: None)
        ctx.meta.register("scoped", lambda: "ok")


_EXTERNAL = """
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin

class External(Plugin):
    id = "external"
    provides = ("external",)
    permissions = (
        PermissionSpec("external.read", "读取", Decision.ALLOW),
        PermissionSpec("external.delete", "删除", Decision.DENY),
        PermissionSpec("external.write", "写入"),
    )

    def setup(self, ctx):
        ctx.register_service("external", ctx)
"""


def test_foreign_service_requires_declaration(tmp_path: Path) -> None:
    class Snoop(Plugin):
        id = "snoop"

        def setup(self, ctx: PluginContext) -> None:
            ctx.require("scoped")

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path), plugins=[ScopedPlugin(), Snoop()]
    )
    with pytest.raises(PluginError):
        runtime.start()
    assert runtime.started is False


def test_declared_soft_dependency_allows_access(tmp_path: Path) -> None:
    seen: list[object] = []

    class Snoop(Plugin):
        id = "snoop"
        optional_requires = ("scoped",)

        def setup(self, ctx: PluginContext) -> None:
            seen.append(ctx.require("scoped"))

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path), plugins=[ScopedPlugin(), Snoop()]
    )
    runtime.start()
    try:
        assert runtime.plugins.order.index("scoped") < runtime.plugins.order.index(
            "snoop"
        )
        assert seen == [runtime.services.require("scoped")]
    finally:
        runtime.stop()


def test_service_registry_ownership_and_calls() -> None:
    registry = ServiceRegistry()
    registry.register("llm", object(), plugin_id="<injected>")
    real = object()
    registry.register("llm", real, plugin_id="llm")
    assert registry.get("llm") is real
    with pytest.raises(ServiceError):
        registry.register("llm", object(), plugin_id="other")

    class Facade:
        def ping(self) -> str:
            return "pong"

        def _secret(self) -> str:  # pragma: no cover - must stay unreachable
            return "nope"

    registry.register("svc", Facade(), plugin_id="plug")
    assert registry.call("svc", "ping") == "pong"
    with pytest.raises(ServiceError):
        registry.call("svc", "_secret")
    assert registry.remove_plugin("plug") == ["svc"]
    assert registry.get("svc") is None


def test_event_bus_drops_subscriptions_physically() -> None:
    bus = EventBus()
    subs = [bus.on("x", lambda event: None, plugin_id="p") for _ in range(3)]
    bus.on("*", lambda event: None, plugin_id="p")
    remaining = bus.on("x", lambda event: None, plugin_id="q")
    assert bus.handler_count("x") == 5

    bus.remove_plugin("p")
    assert bus.handler_count("x") == 1
    assert all(not sub.active for sub in subs)

    remaining.cancel()
    assert bus.handler_count() == 0
    assert not bus._handlers


def _write_external(path: Path, body: str = _EXTERNAL) -> Path:
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def test_hot_plug_unload_and_reload(tmp_path: Path) -> None:
    plugin_file = _write_external(tmp_path / "ext_plugin.py")
    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    runtime.start()
    try:
        loaded = runtime.load_plugin(str(plugin_file))
        assert loaded.id == "external"
        assert runtime.services.owner("external") == "external"
        assert "external" in runtime.plugins.loaded

        class Dependent(Plugin):
            id = "dependent"
            requires = ("external",)

            def setup(self, ctx: PluginContext) -> None:
                pass

        runtime.add_plugin(Dependent())
        assert runtime.plugins.loaded[-1] == "dependent"

        with pytest.raises(PluginError):
            runtime.unload_plugin("external")

        removed = runtime.unload_plugin("external", cascade=True)
        assert removed == ["dependent", "external"]
        assert "external" not in runtime.services

        runtime.load_plugin(str(plugin_file))
        assert runtime.reload_plugin("external").id == "external"
    finally:
        runtime.stop()


def test_dynamic_load_validates_dependencies(tmp_path: Path) -> None:
    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    runtime.start()

    class Orphan(Plugin):
        id = "orphan"
        requires = ("missing",)

    try:
        with pytest.raises(PluginError):
            runtime.load_plugin(Orphan())
        assert "orphan" not in runtime.plugins.loaded
    finally:
        runtime.stop()


def test_missing_optional_dependency(tmp_path: Path) -> None:
    class Soft(Plugin):
        id = "soft"
        optional_requires = ("absent",)
        provides = ("soft",)

        def setup(self, ctx: PluginContext) -> None:
            ctx.register_service("soft", "available")

    runtime = build_runtime(AppConfig(data_dir=tmp_path), plugins=[Soft()])
    runtime.start()
    try:
        assert runtime.services.require("soft") == "available"
    finally:
        runtime.stop()


def test_context_cleanup_removes_owned_services_and_events(tmp_path):
    runtime = build_runtime(AppConfig(data_dir=tmp_path), plugins=[ScopedPlugin()])
    runtime.start()
    assert runtime.bus.handler_count("scoped.event") == 1
    runtime.stop()
    assert runtime.services.get("scoped") is None
    assert runtime.bus.handler_count("scoped.event") == 0


def test_permissions_follow_current_account_and_reload(tmp_path: Path) -> None:
    path = _write_external(tmp_path / "external.py")
    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    runtime.start()
    try:
        user = runtime.central_db.upsert_canvas_user(
            "10001",
            login_id="student",
            display_name="Student",
            canvas_base_url=runtime.config.canvas_base_url,
            canvas_token="test",
            initial_stt=0,
            initial_llm=0,
        )
        runtime.load_plugin(str(path))
        ctx = runtime.services.require("external")
        with user_context(None):
            assert not ctx.can("external.read")
            with pytest.raises(PermissionError):
                ctx.require_permission("external.read")
        with user_context(user["id"]):
            assert ctx.can("external.read")
            assert not ctx.can("external.write")
            runtime.central_db.set_user_roles(user["id"], {"user", "root"})
            ctx.require_permission("external.write")
            with pytest.raises(PermissionError):
                ctx.require_permission("external.delete")
            _write_external(
                path, _EXTERNAL.replace("external.read", "external.preview")
            )
            runtime.reload_plugin("external")
            ctx = runtime.services.require("external")
            assert not ctx.can("external.read")
            assert ctx.can("external.preview")
            runtime.unload_plugin("external")
            assert not ctx.can("external.preview")
    finally:
        runtime.stop()


@pytest.mark.parametrize(
    "name", ["external.read", "other.read", "external.Bad", "admin.test"]
)
def test_invalid_permission_rejected_before_setup(tmp_path: Path, name: str) -> None:
    class Invalid(Plugin):
        id = "external"
        permissions = (
            PermissionSpec("external.read", "读取"),
            PermissionSpec(name, "测试"),
        )

        def setup(self, ctx):
            pytest.fail()

    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    runtime.start()
    try:
        with pytest.raises(PluginError) as error:
            runtime.load_plugin(Invalid())
        assert name in str(error.value)
        assert "external.read" not in runtime.permissions.granted(frozenset({"root"}))
    finally:
        runtime.stop()


@pytest.mark.parametrize("dynamic", [True, False])
def test_setup_failure_revokes_permissions(tmp_path: Path, dynamic: bool) -> None:
    class Broken(Plugin):
        id = "broken"
        permissions = (PermissionSpec("broken.run", "执行", Decision.ALLOW),)

        def setup(self, ctx):
            assert "broken.run" in runtime.permissions.granted(frozenset({"user"}))
            raise RuntimeError

    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    try:
        if dynamic:
            runtime.start()
        else:
            runtime.add_plugin(Broken())
        with pytest.raises(PluginError) as error:
            if dynamic:
                runtime.load_plugin(Broken())
            else:
                runtime.start()
        assert type(error.value.__cause__) is RuntimeError
        assert "broken.run" not in runtime.permissions.granted(frozenset({"root"}))
    finally:
        runtime.stop()
