from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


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
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> TelemetryConfig:
        section = dict(raw) if isinstance(raw, Mapping) else {}
        endpoint = str(section.get("endpoint") or "http://127.0.0.1:4318").strip()
        enabled = _parse_bool(section.get("enabled"), False)
        service_name = (
            str(section.get("service_name") or "sjtu-skipper").strip()
            or "sjtu-skipper"
        )
        headers = parse_headers(section.get("headers") or {})
        traces = _parse_bool(
            section.get("traces", section.get("traces_enabled")), True
        )
        metrics = _parse_bool(
            section.get("metrics", section.get("metrics_enabled")), True
        )
        logs = _parse_bool(section.get("logs", section.get("logs_enabled")), False)
        interval = max(1, int(section.get("export_interval_seconds", 30)))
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

    @classmethod
    def from_yaml_file(cls, config_file: Path) -> TelemetryConfig:
        if not config_file.is_file():
            return cls()
        try:
            parsed = yaml.safe_load(config_file.read_text("utf-8"))
        except (OSError, yaml.YAMLError):
            return cls()
        if isinstance(parsed, Mapping) and isinstance(parsed.get("telemetry"), Mapping):
            return cls.from_mapping(parsed["telemetry"])
        return cls()
