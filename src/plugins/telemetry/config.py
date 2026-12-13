from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def parse_headers(raw: str | Mapping[str, str] | None) -> dict[str, str]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in raw.items()
        ):
            raise ValueError("OTLP headers must be a mapping of strings")
        return {key.strip(): value.strip() for key, value in raw.items() if key.strip()}
    text = str(raw).strip()
    if not text:
        return {}
    if text.startswith("{"):
        headers = json.loads(text)
        if not isinstance(headers, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in headers.items()
        ):
            raise ValueError("OTLP headers must be a JSON object of strings")
        return headers
    headers: dict[str, str] = {}
    for pair in text.split(","):
        key, separator, value = pair.partition("=")
        if not separator or not key.strip():
            raise ValueError("OTLP headers must use Key=Value pairs")
        headers[key.strip()] = value.strip()
    return headers


def _parse_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


@dataclass(frozen=True, slots=True)
class TelemetryConfig:
    enabled: bool = False
    endpoint: str = "http://127.0.0.1:4318"
    service_name: str = "sjtu-skipper"
    headers: dict[str, str] = field(default_factory=dict)
    traces: bool = True
    metrics: bool = True
    logs: bool = False
    export_interval_seconds: int = 30

    def to_runtime_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "endpoint": self.endpoint.rstrip("/"),
            "service_name": self.service_name,
            "headers": dict(self.headers),
            "traces": self.traces,
            "metrics": self.metrics,
            "logs": self.logs,
            "export_interval_ms": max(1, self.export_interval_seconds) * 1000,
        }

    @classmethod
    def from_platform(
        cls,
        *,
        config_file: Path | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> TelemetryConfig:
        """Load platform-wide telemetry config from `[telemetry]` in `agent.toml` and env vars."""
        env = os.environ if environ is None else environ
        toml_section: dict[str, Any] = {}
        candidate = config_file
        if candidate is None:
            env_cfg = env.get("LECTURE_AGENT_CONFIG", "").strip()
            if env_cfg:
                candidate = Path(env_cfg)
        if candidate is not None and candidate.is_file():
            try:
                parsed = tomllib.loads(candidate.read_text("utf-8"))
                if isinstance(parsed.get("telemetry"), dict):
                    toml_section = dict(parsed["telemetry"])
            except (OSError, tomllib.TOMLDecodeError):
                toml_section = {}

        otel_endpoint = env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        skipper_endpoint = env.get("SKIPPER_TELEMETRY_ENDPOINT", "").strip()
        endpoint = (
            skipper_endpoint
            or otel_endpoint
            or str(toml_section.get("endpoint") or "http://127.0.0.1:4318")
        ).strip()

        enabled_default = bool(toml_section.get("enabled", False)) or bool(
            skipper_endpoint or otel_endpoint
        )
        enabled = _parse_bool(
            env.get("SKIPPER_TELEMETRY_ENABLED"),
            enabled_default,
        )
        service_name = (
            env.get("SKIPPER_TELEMETRY_SERVICE_NAME", "").strip()
            or env.get("OTEL_SERVICE_NAME", "").strip()
            or str(toml_section.get("service_name") or "sjtu-skipper").strip()
            or "sjtu-skipper"
        )
        raw_headers = (
            env.get("SKIPPER_TELEMETRY_HEADERS")
            or env.get("OTEL_EXPORTER_OTLP_HEADERS")
            or toml_section.get("headers")
            or ""
        )
        headers = parse_headers(raw_headers)
        traces = _parse_bool(
            env.get("SKIPPER_TELEMETRY_TRACES"),
            _parse_bool(
                toml_section.get("traces", toml_section.get("traces_enabled")), True
            ),
        )
        metrics = _parse_bool(
            env.get("SKIPPER_TELEMETRY_METRICS"),
            _parse_bool(
                toml_section.get("metrics", toml_section.get("metrics_enabled")), True
            ),
        )
        logs = _parse_bool(
            env.get("SKIPPER_TELEMETRY_LOGS"),
            _parse_bool(
                toml_section.get("logs", toml_section.get("logs_enabled")), False
            ),
        )
        raw_interval = env.get("SKIPPER_TELEMETRY_EXPORT_INTERVAL_SECONDS")
        if raw_interval is not None and str(raw_interval).strip():
            interval = max(1, int(raw_interval))
        else:
            interval = max(1, int(toml_section.get("export_interval_seconds", 30)))

        return cls(
            enabled=enabled,
            endpoint=endpoint,
            service_name=service_name,
            headers=headers,
            traces=traces,
            metrics=metrics,
            logs=logs,
            export_interval_seconds=interval,
        )
