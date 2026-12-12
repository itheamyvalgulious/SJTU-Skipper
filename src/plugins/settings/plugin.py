from __future__ import annotations

from typing import Any

from core.plugin import Plugin, PluginContext

from .store import SettingsService, UserSettingsStoreRegistry


class SettingsPlugin(Plugin):
    id = "settings"
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ("settings",)

    def __init__(self) -> None:
        self.store: UserSettingsStoreRegistry | None = None
        self.service: SettingsService | None = None

    def setup(self, ctx: PluginContext) -> None:
        self.store = UserSettingsStoreRegistry(
            ctx.data_dir / "users", logger_=ctx.logger
        )
        self.service = SettingsService(
            self.store, emit=ctx.events.emit, logger_=ctx.logger
        )
        ctx.register_service("settings", self.service)

    def teardown(self) -> None:
        self.service = None
        self.store = None

    def schema(self) -> list[dict[str, Any]]:
        return self._service().schema()

    def update_values(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._service().update_values(values)

    def _service(self) -> SettingsService:
        if self.service is None:
            raise RuntimeError("The settings service is unavailable")
        return self.service


__all__ = ["SettingsPlugin"]
