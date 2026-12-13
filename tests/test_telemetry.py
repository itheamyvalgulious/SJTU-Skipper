from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest
from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from config import AppConfig
from core.runtime import build_runtime
from plugins.llm_core.plugin import LLMPlugin
from plugins.settings import SettingsPlugin
from plugins.telemetry import (
    TelemetryConfig,
    TelemetryPlugin,
    TelemetryService,
    parse_headers,
)


def test_parse_headers() -> None:
    assert parse_headers("") == {}
    assert parse_headers('{"Authorization": "Bearer tok", "X-Org": "sjtu"}') == {
        "Authorization": "Bearer tok",
        "X-Org": "sjtu",
    }
    assert parse_headers("Authorization=Bearer tok, X-Org = sjtu ") == {
        "Authorization": "Bearer tok",
        "X-Org": "sjtu",
    }
    with pytest.raises(ValueError):
        parse_headers("not-a-pair")
    with pytest.raises(ValueError):
        parse_headers('{"count": 1}')


def test_telemetry_scope_signals() -> None:
    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))

    metric_reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[metric_reader])

    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))

    service = TelemetryService(
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        logger_provider=logger_provider,
    )
    try:
        scope = service.scope("sjtu_skipper.custom", owner="custom")
        calls = scope.counter("custom.calls", unit="{call}")
        active = scope.up_down_counter("custom.active")
        latency = scope.histogram("custom.latency", unit="s")
        queue_len = [3]
        scope.observable_gauge(
            "custom.queue",
            lambda: [(queue_len[0], {"lane": "main"})],
        )

        calls.add(2, {"ok": True})
        active.add(1)
        active.add(-1)
        latency.record(0.25, {"lane": "main"})

        with scope.span("custom.work", kind=SpanKind.CLIENT, attributes={"id": 1}):
            pass
        with pytest.raises(RuntimeError), scope.span("custom.fail"):
            raise RuntimeError("boom")
        scope.record_span(
            "custom.async",
            start_time_ns=1_000,
            end_time_ns=2_500,
            error="timeout",
        )
        scope.emit_log(
            "processed item",
            severity=SeverityNumber.WARN,
            event_name="custom.warn",
            attributes={"id": 1},
        )

        spans = {span.name: span for span in span_exporter.get_finished_spans()}
        assert spans["custom.work"].kind is SpanKind.CLIENT
        assert spans["custom.work"].attributes["id"] == 1
        assert spans["custom.fail"].status.status_code is StatusCode.ERROR
        assert spans["custom.async"].status.status_code is StatusCode.ERROR

        data = metric_reader.get_metrics_data()
        metrics = {
            metric.name: metric
            for rm in data.resource_metrics
            for sm in rm.scope_metrics
            for metric in sm.metrics
        }
        assert metrics["custom.calls"].data.data_points[0].value == 2
        assert metrics["custom.active"].data.data_points[0].value == 0
        assert metrics["custom.latency"].data.data_points[0].sum == pytest.approx(0.25)
        assert metrics["custom.queue"].data.data_points[0].value == 3

        logs = log_exporter.get_finished_logs()
        assert len(logs) == 1
        assert logs[0].log_record.body == "processed item"
        assert logs[0].log_record.event_name == "custom.warn"

        service.unregister_owner("custom")
        queue_len[0] = 99
        after = metric_reader.get_metrics_data()
        after_metrics = {
            metric.name: metric
            for rm in after.resource_metrics
            for sm in rm.scope_metrics
            for metric in sm.metrics
        }
        assert "custom.queue" not in after_metrics
    finally:
        service.shutdown()


def test_platform_telemetry_env_toml_and_no_user_settings(
    tmp_path: Path, monkeypatch
) -> None:
    toml_file = tmp_path / "agent.toml"
    toml_file.write_text(
        """
[telemetry]
enabled = false
endpoint = "http://127.0.0.1:4318"
service_name = "toml-skipper"
headers = "Authorization=Bearer toml-secret"
export_interval_seconds = 20
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("SKIPPER_TELEMETRY_SERVICE_NAME", "env-skipper")

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path / "data"),
        plugins=[SettingsPlugin(), TelemetryPlugin(config_file=toml_file)],
    )
    runtime.start()
    try:
        settings = runtime.services.require("settings")
        telemetry = runtime.services.require("telemetry")
        # Telemetry settings MUST NOT appear in per-user SettingsService
        assert not any(s.key.startswith("telemetry.") for s in settings.specs())

        cfg = telemetry.config()
        assert cfg.service_name == "env-skipper"
        assert cfg.headers == {"Authorization": "Bearer toml-secret"}
        assert cfg.export_interval_seconds == 20

        seen: list[TelemetryConfig] = []
        telemetry.on_config_change(seen.append, owner="observer")
        telemetry.reconfigure(
            TelemetryConfig(
                enabled=False,
                service_name="reconfigured-skipper",
                headers={"X-Platform": "1"},
            )
        )
        assert seen[-1].service_name == "reconfigured-skipper"
        telemetry.unregister_owner("observer")
    finally:
        runtime.stop()


def test_llm_plugin_forwards_telemetry_config_and_span_only_user_id(
    tmp_path: Path, monkeypatch
) -> None:
    from core.context import user_context

    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    metric_reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[metric_reader])

    service = TelemetryService(
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
    )
    try:
        scope = service.scope("sjtu_skipper.test", owner="test")
        counter = scope.counter("test.tokens", unit="{token}")
        with (
            user_context("u-trace-user"),
            scope.span("llm.call", attributes={"sjtu_skipper.role": "note_writer"}),
        ):
            counter.add(42, {"sjtu_skipper.role": "note_writer"})

        finished = span_exporter.get_finished_spans()
        assert len(finished) == 1
        assert finished[0].attributes["sjtu_skipper.user_id"] == "u-trace-user"
        assert finished[0].attributes["sjtu_skipper.role"] == "note_writer"

        mdata = metric_reader.get_metrics_data()
        pts = [
            dp
            for rm in mdata.resource_metrics
            for sm in rm.scope_metrics
            for m in sm.metrics
            for dp in m.data.data_points
        ]
        assert len(pts) == 1
        assert "sjtu_skipper.user_id" not in dict(pts[0].attributes)
        assert dict(pts[0].attributes)["sjtu_skipper.role"] == "note_writer"
    finally:
        service.shutdown()

    runtime = build_runtime(
        AppConfig(data_dir=tmp_path),
        plugins=[SettingsPlugin(), TelemetryPlugin(), LLMPlugin()],
    )
    runtime.start()
    try:
        llm = runtime.services.require("llm")
        telemetry = runtime.services.require("telemetry")
        configure = mock.Mock()
        monkeypatch.setattr(llm, "configure_telemetry", configure)

        telemetry.reconfigure(
            TelemetryConfig(enabled=False, service_name="skipper-live")
        )
        configure.assert_called_once()
        payload = configure.call_args.args[0]
        assert payload["service_name"] == "skipper-live"
        assert payload["enabled"] is False
    finally:
        runtime.stop()
