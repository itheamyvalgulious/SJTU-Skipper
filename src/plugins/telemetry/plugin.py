from __future__ import annotations

from core.plugin import Plugin, PluginContext

from .config import TelemetryConfig
from .service import TelemetryService


class TelemetryPlugin(Plugin):
    """Platform-wide OpenTelemetry service configured via ``config.yaml``."""

    id = "telemetry"
    requires = ()
    provides = ("telemetry",)

    def __init__(self) -> None:
        self._service = TelemetryService()
        self._scheduler = None

    def setup(self, ctx: PluginContext) -> None:
        app_cfg = ctx.service("app_config")
        self._service.reconfigure(TelemetryConfig.from_mapping(app_cfg.telemetry))
        ctx.register_service("telemetry", self._service)
        self._scheduler = ctx.scheduler
        if self._scheduler is not None:
            self._scheduler.attach_telemetry(
                self._service.scope("sjtu_skipper.scheduler", owner=self.id)
            )

    def teardown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.attach_telemetry(None)
            self._scheduler = None
        self._service.unregister_owner(self.id)
        self._service.shutdown()
