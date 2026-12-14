from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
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
        if not isinstance(headers, dict):
            raise ValueError("OTLP headers must be a JSON object of strings")
        return parse_headers(headers)
    headers: dict[str, str] = {}
    for pair in text.split(","):
        key, separator, value = pair.partition("=")
        if not separator or not key.strip():
            raise ValueError("OTLP headers must use Key=Value pairs")
        headers[key.strip()] = value.strip()
    return headers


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
            "endpoint": self.endpoint.strip().rstrip("/"),
            "service_name": self.service_name,
            "headers": dict(self.headers),
            "traces": self.traces,
            "metrics": self.metrics,
            "logs": self.logs,
            "export_interval_ms": max(1, self.export_interval_seconds) * 1000,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> TelemetryConfig:
        from config import coerce_bool

        values = dict(raw)
        defaults = cls()
        for name in ("enabled", "traces", "metrics", "logs"):
            if name in values:
                values[name] = coerce_bool(values[name], getattr(defaults, name))
        if "headers" in values:
            values["headers"] = parse_headers(values["headers"])
        if "export_interval_seconds" in values:
            values["export_interval_seconds"] = max(
                1, int(values["export_interval_seconds"])
            )
        return cls(**values)
