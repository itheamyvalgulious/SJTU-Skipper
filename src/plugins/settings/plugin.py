from __future__ import annotations

from typing import Any, Literal

from core.plugin import Plugin, PluginContext

from .store import SettingsService, SettingsStore, UserSettingsStoreRegistry


class SettingsPlugin(Plugin):
    id = "settings"
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ("settings",)

    def __init__(self) -> None:
        self.store: UserSettingsStoreRegistry | None = None
        self.server_store: SettingsStore | None = None
        self.service: SettingsService | None = None

    def setup(self, ctx: PluginContext) -> None:
        app_cfg = ctx.service("app_config")
        server_defaults = getattr(app_cfg, "server_settings", None) or {}
        user_defaults = getattr(app_cfg, "user_defaults", None) or {}
        self.store = UserSettingsStoreRegistry(
            ctx.data_dir / "users", logger_=ctx.logger
        )
        self.server_store = SettingsStore(
            ctx.data_dir / "server_settings.json", logger_=ctx.logger
        )
        self.service = SettingsService(
            self.store,
            server_store=self.server_store,
            server_defaults=server_defaults,
            user_defaults=user_defaults,
            emit=ctx.events.emit,
            logger_=ctx.logger,
        )
        ctx.register_service("settings", self.service)

    def teardown(self) -> None:
        self.service = None
        self.server_store = None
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
