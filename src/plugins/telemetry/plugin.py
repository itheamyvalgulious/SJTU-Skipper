from __future__ import annotations

from pathlib import Path

from core.plugin import Plugin, PluginContext

from .config import TelemetryConfig
from .service import TelemetryService


class TelemetryPlugin(Plugin):
    """Platform-wide OpenTelemetry service configured via ``config.yaml``."""

    id = "telemetry"
    requires = ()
    provides = ("telemetry",)

    def __init__(self, *, config_file: Path | None = None) -> None:
        self._service = TelemetryService()
        self._config_file = config_file

    def setup(self, ctx: PluginContext) -> None:
        ctx.register_service("telemetry", self._service)
        if self._config_file is not None:
            self._service.reconfigure(TelemetryConfig.from_yaml_file(self._config_file))
            return
        app_cfg = ctx.service("app_config")
        if app_cfg is not None and getattr(app_cfg, "telemetry", None):
            self._service.reconfigure(TelemetryConfig.from_mapping(app_cfg.telemetry))
            return
        default_yaml = ctx.data_dir.parent / "config.yaml"
        self._service.reconfigure(TelemetryConfig.from_yaml_file(default_yaml))

    def teardown(self) -> None:
        self._service.shutdown()
