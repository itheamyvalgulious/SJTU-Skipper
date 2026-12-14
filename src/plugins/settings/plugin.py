from __future__ import annotations

from typing import Any, Literal

from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext

from .store import SettingsService, UserSettingsStoreRegistry


class SettingsPlugin(Plugin):
    id = "settings"
    permissions = (
        PermissionSpec("settings.personal.read", "查看个人设置", Decision.ALLOW),
        PermissionSpec("settings.personal.write", "修改个人设置", Decision.ALLOW),
    )
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ("settings",)

    def __init__(self) -> None:
        self.store: UserSettingsStoreRegistry | None = None
        self.service: SettingsService | None = None

    def setup(self, ctx: PluginContext) -> None:
        app_cfg = ctx.service("app_config")
        user_defaults = getattr(app_cfg, "user_defaults", None) or {}
        self.store = UserSettingsStoreRegistry(
            ctx.data_dir / "users", logger_=ctx.logger
        )
        self.service = SettingsService(
            self.store,
            config=app_cfg,
            user_defaults=user_defaults,
            emit=ctx.events.emit,
            logger_=ctx.logger,
        )
        ctx.register_service("settings", self.service)

    def teardown(self) -> None:
        self.service = None
        self.store = None

    def schema(
        self, *, scope: Literal["user", "server"] | None = None
    ) -> list[dict[str, Any]]:
        return self._service().schema(scope=scope)

    def update_values(
        self,
        values: dict[str, Any],
        *,
        scope: Literal["user", "server"] | None = None,
    ) -> dict[str, Any]:
        return self._service().update_values(values, scope=scope)

    def update_server_values(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._service().update_server_values(values)

    def _service(self) -> SettingsService:
        if self.service is None:
            raise RuntimeError("The settings service is unavailable")
        return self.service


__all__ = ["SettingsPlugin"]
