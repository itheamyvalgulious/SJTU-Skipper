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

    def setup(self, ctx: PluginContext) -> None:
        app_cfg = ctx.service("app_config")
        self._service.reconfigure(TelemetryConfig.from_mapping(app_cfg.telemetry))
        ctx.register_service("telemetry", self._service)

    def teardown(self) -> None:
        self._service.shutdown()
