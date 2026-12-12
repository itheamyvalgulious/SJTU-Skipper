from __future__ import annotations

from pathlib import Path

from core.plugin import Plugin, PluginContext

from .config import TelemetryConfig
from .service import TelemetryService


class TelemetryPlugin(Plugin):
    """Platform-wide OpenTelemetry service (configured via env vars / `agent.toml`, never user settings)."""

    id = "telemetry"
    requires = ()
    provides = ("telemetry",)

    def __init__(self, *, config_file: Path | None = None) -> None:
        self._service = TelemetryService()
        self._config_file = config_file

    def setup(self, ctx: PluginContext) -> None:
        ctx.register_service("telemetry", self._service)
        cfg_file = self._config_file
        if cfg_file is None:
            default_toml = ctx.data_dir.parent / "agent.toml"
            if default_toml.is_file():
                cfg_file = default_toml
        self._service.reconfigure(TelemetryConfig.from_platform(config_file=cfg_file))

    def teardown(self) -> None:
        self._service.shutdown()
