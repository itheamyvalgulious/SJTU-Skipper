from __future__ import annotations

import threading
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import ExitStack, contextmanager
from time import monotonic, time_ns
from typing import Any

from opentelemetry._logs import LogRecord, SeverityNumber
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.metrics import Observation
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NoOpTracer, Span, SpanKind, StatusCode

from core.context import get_current_user_id

from .config import TelemetryConfig

GaugeCallback = Callable[[], Iterable[tuple[int | float, Mapping[str, Any]]]]
GaugeKey = tuple[str, str, str, str, str]


class _MetricHandle:
    def __init__(
        self, scope: TelemetryScope, name: str, unit: str, description: str
    ) -> None:
        self._scope = scope
        self._name = name
        self._unit = unit
        self._description = description
        self._instrument: Any = None

    def _bind(self, provider: Any) -> None:
        raise NotImplementedError


class CounterHandle(_MetricHandle):
    def _bind(self, provider: Any) -> None:
        self._instrument = (
            provider.get_meter(self._scope.name, self._scope.version).create_counter(
                self._name, unit=self._unit, description=self._description
            )
            if provider is not None
            else None
        )

    def add(self, amount: float, attributes: Mapping[str, Any] | None = None) -> None:
        with self._scope._service._lock:
            if self._instrument is not None:
                self._instrument.add(amount, attributes)


class UpDownCounterHandle(CounterHandle):
    def _bind(self, provider: Any) -> None:
        self._instrument = (
            provider.get_meter(
                self._scope.name, self._scope.version
            ).create_up_down_counter(
                self._name, unit=self._unit, description=self._description
            )
            if provider is not None
            else None
        )


class HistogramHandle(_MetricHandle):
    def _bind(self, provider: Any) -> None:
        self._instrument = (
            provider.get_meter(self._scope.name, self._scope.version).create_histogram(
                self._name, unit=self._unit, description=self._description
            )
            if provider is not None
            else None
        )

    def record(
        self, amount: float, attributes: Mapping[str, Any] | None = None
    ) -> None:
        with self._scope._service._lock:
            if self._instrument is not None:
                self._instrument.record(amount, attributes)


class GaugeHandle(_MetricHandle):
    def __init__(
        self,
        scope: TelemetryScope,
        name: str,
        callback: GaugeCallback,
        unit: str,
        description: str,
    ) -> None:
        super().__init__(scope, name, unit, description)
        self._callback: GaugeCallback | None = callback
        self._key: GaugeKey = (scope.name, scope.version, name, unit, description)

    def _bind(self, provider: Any) -> None:
        self._instrument = None
        if provider is None:
            return
        service = self._scope._service
        if self._key not in service._bound_gauges:
            key = self._key

            def observe(_options: Any) -> Iterable[Observation]:
                with service._lock:
                    if provider is not service._meter_provider:
                        return
                    callbacks = tuple(
                        handle._callback
                        for handle in service._gauges.get(key, ())
                        if handle._callback is not None
                    )
                for callback in callbacks:
                    for value, attributes in callback():
                        yield Observation(value, attributes)

            service._bound_gauges[self._key] = provider.get_meter(
                self._scope.name, self._scope.version
            ).create_observable_gauge(
                self._name,
                callbacks=[observe],
                unit=self._unit,
                description=self._description,
            )
        self._instrument = service._bound_gauges[self._key]


class TelemetryScope:
    def __init__(
        self, service: TelemetryService, name: str, version: str, owner: str
    ) -> None:
        self._service = service
        self.name = name
        self.version = version
        self.owner = owner

    def counter(
        self, name: str, *, unit: str = "", description: str = ""
    ) -> CounterHandle:
        handle = CounterHandle(self, name, unit, description)
        self._service._register(handle)
        return handle

    def up_down_counter(
        self, name: str, *, unit: str = "", description: str = ""
    ) -> UpDownCounterHandle:
        handle = UpDownCounterHandle(self, name, unit, description)
        self._service._register(handle)
        return handle

    def histogram(
        self, name: str, *, unit: str = "", description: str = ""
    ) -> HistogramHandle:
        handle = HistogramHandle(self, name, unit, description)
        self._service._register(handle)
        return handle

    def observable_gauge(
        self,
        name: str,
        callback: GaugeCallback,
        *,
        unit: str = "",
        description: str = "",
    ) -> GaugeHandle:
        handle = GaugeHandle(self, name, callback, unit, description)
        self._service._register(handle)
        return handle

    def _tracer(self) -> Any:
        with self._service._lock:
            provider = self._service._tracer_provider
            return (
                provider.get_tracer(self.name, self.version)
                if provider
                else NoOpTracer()
            )

    @staticmethod
    def _span_attributes(
        attributes: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        uid = get_current_user_id()
        if not uid and attributes is None:
            return None
        merged = dict(attributes or {})
        if uid and "sjtu_skipper.user_id" not in merged:
            merged["sjtu_skipper.user_id"] = uid
        return merged

    def start_span(
        self,
        name: str,
        *,
        attributes: Mapping[str, Any] | None = None,
        context: Context | None = None,
    ) -> Span:
        return self._tracer().start_span(
            name, attributes=self._span_attributes(attributes), context=context
        )

    @contextmanager
    def span(
        self,
        name: str,
        *,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Mapping[str, Any] | None = None,
    ) -> Generator[Any]:
        with self._tracer().start_as_current_span(
            name,
            kind=kind,
            attributes=self._span_attributes(attributes),
            record_exception=True,
            set_status_on_exception=True,
        ) as span:
            yield span

    def record_span(
        self,
        name: str,
        *,
        start_time_ns: int,
        end_time_ns: int,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        span = self._tracer().start_span(
            name,
            kind=kind,
            attributes=self._span_attributes(attributes),
            start_time=start_time_ns,
        )
        if error is not None:
            span.set_status(StatusCode.ERROR, error)
        span.end(end_time=end_time_ns)

    def emit_log(
        self,
        body: str,
        *,
        severity: SeverityNumber = SeverityNumber.INFO,
        event_name: str = "",
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        with self._service._lock:
            provider = self._service._logger_provider
            if provider is not None:
                provider.get_logger(self.name, self.version).emit(
                    LogRecord(
                        timestamp=time_ns(),
                        body=body,
                        severity_number=severity,
                        attributes=attributes,
                        event_name=event_name,
                    )
                )


class TelemetryService:
    def __init__(
        self, tracer_provider=None, meter_provider=None, logger_provider=None
    ) -> None:
        self._lock = threading.RLock()
        self._change_lock = threading.RLock()
        self._tracer_provider = tracer_provider
        self._meter_provider = meter_provider
        self._logger_provider = logger_provider
        self._config = TelemetryConfig(
            enabled=any(
                provider is not None
                for provider in (tracer_provider, meter_provider, logger_provider)
            )
        )
        self._handles: list[_MetricHandle] = []
        self._gauges: dict[GaugeKey, list[GaugeHandle]] = {}
        self._bound_gauges: dict[GaugeKey, Any] = {}
        self._listeners: list[tuple[str, Callable[[TelemetryConfig], None]]] = []

    def config(self) -> TelemetryConfig:
        with self._lock:
            return self._config

    def scope(self, name: str, *, version: str = "", owner: str = "") -> TelemetryScope:
        return TelemetryScope(self, name, version, owner)

    def _register(self, handle: _MetricHandle) -> None:
        with self._lock:
            handle._bind(self._meter_provider)
            self._handles.append(handle)
            if isinstance(handle, GaugeHandle):
                self._gauges.setdefault(handle._key, []).append(handle)

    @staticmethod
    def _shutdown_providers(providers: Iterable[Any]) -> None:
        with ExitStack() as cleanup:
            for provider in providers:
                if provider is not None:
                    cleanup.callback(provider.shutdown)

    @staticmethod
    def _build_providers(config: TelemetryConfig) -> tuple[Any, Any, Any]:
        if not config.enabled or not config.endpoint.strip():
            return None, None, None
        endpoint = config.endpoint.strip().rstrip("/")
        resource = Resource({"service.name": config.service_name})
        tracer = meter = logger = None
        with ExitStack() as cleanup:
            if config.traces:
                tracer = TracerProvider(resource=resource, shutdown_on_exit=False)
                cleanup.callback(tracer.shutdown)
                tracer.add_span_processor(
                    BatchSpanProcessor(
                        OTLPSpanExporter(
                            endpoint=f"{endpoint}/v1/traces",
                            headers=config.headers,
                        )
                    )
                )
            if config.metrics:
                reader = PeriodicExportingMetricReader(
                    OTLPMetricExporter(
                        endpoint=f"{endpoint}/v1/metrics",
                        headers=config.headers,
                    ),
                    export_interval_millis=max(1, config.export_interval_seconds)
                    * 1000,
                )
                cleanup.callback(reader.shutdown)
                meter = MeterProvider(
                    resource=resource, metric_readers=[reader], shutdown_on_exit=False
                )
            if config.logs:
                logger = LoggerProvider(resource=resource, shutdown_on_exit=False)
                cleanup.callback(logger.shutdown)
                logger.add_log_record_processor(
                    BatchLogRecordProcessor(
                        OTLPLogExporter(
                            endpoint=f"{endpoint}/v1/logs",
                            headers=config.headers,
                        )
                    )
                )
            cleanup.pop_all()
        return tracer, meter, logger

    def reconfigure(self, config: TelemetryConfig) -> None:
        with self._change_lock:
            with self._lock:
                if config == self._config:
                    return
            providers = self._build_providers(config)
            with ExitStack() as cleanup:
                cleanup.callback(self._shutdown_providers, providers)
                with self._lock:
                    old = (
                        self._tracer_provider,
                        self._meter_provider,
                        self._logger_provider,
                    )
                    gauges = self._bound_gauges
                    instruments = [handle._instrument for handle in self._handles]
                    self._bound_gauges = {}
                    try:
                        for handle in self._handles:
                            handle._bind(providers[1])
                    except Exception:
                        self._bound_gauges = gauges
                        for handle, instrument in zip(
                            self._handles, instruments, strict=True
                        ):
                            handle._instrument = instrument
                        raise
                    (
                        self._tracer_provider,
                        self._meter_provider,
                        self._logger_provider,
                    ) = providers
                    self._config = config
                    listeners = tuple(callback for _, callback in self._listeners)
                    cleanup.pop_all()
            self._shutdown_providers(old)
            for callback in listeners:
                callback(config)

    def on_config_change(
        self, callback: Callable[[TelemetryConfig], None], *, owner: str = ""
    ) -> Callable[[], None]:
        listener = (owner, callback)
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                self._listeners[:] = [
                    item for item in self._listeners if item is not listener
                ]

        return unsubscribe

    def unregister_owner(self, owner: str) -> None:
        with self._lock:
            retained = []
            for handle in self._handles:
                if handle._scope.owner != owner:
                    retained.append(handle)
                    continue
                handle._instrument = None
                if isinstance(handle, GaugeHandle):
                    handle._callback = None
                    self._gauges[handle._key].remove(handle)
                    if not self._gauges[handle._key]:
                        del self._gauges[handle._key]
            self._handles = retained
            self._listeners[:] = [item for item in self._listeners if item[0] != owner]

    def flush(self, timeout_ms: int = 5000) -> bool:
        deadline = monotonic() + timeout_ms / 1000
        with self._change_lock:
            with self._lock:
                providers = (
                    self._tracer_provider,
                    self._meter_provider,
                    self._logger_provider,
                )
            flushed = True
            for provider in providers:
                if provider is not None:
                    remaining = max(0, int((deadline - monotonic()) * 1000))
                    flushed = (
                        bool(provider.force_flush(timeout_millis=remaining)) and flushed
                    )
            return flushed

    def shutdown(self) -> None:
        with self._change_lock:
            with self._lock:
                providers = (
                    self._tracer_provider,
                    self._meter_provider,
                    self._logger_provider,
                )
                self._tracer_provider = self._meter_provider = self._logger_provider = (
                    None
                )
                self._config = TelemetryConfig()
                for handle in self._handles:
                    handle._instrument = None
                    if isinstance(handle, GaugeHandle):
                        handle._callback = None
                self._handles.clear()
                self._gauges.clear()
                self._bound_gauges.clear()
                self._listeners.clear()
            self._shutdown_providers(providers)
