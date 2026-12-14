from __future__ import annotations

import subprocess
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest import mock

import pytest
from opentelemetry import trace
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

from config import AppConfig, load_config
from core.context import user_context
from core.runtime import build_runtime
from core.scheduler import (
    PhaseDep,
    PhaseWorkspace,
    SchedulerEngine,
    Scope,
    StepContext,
    StepGroupSpec,
    StepOutcome,
    StepSpec,
    TaskState,
)
from core.scheduler.telemetry import current_task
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


class _Signals:
    def __init__(self, *, traces=True, metrics=True, logs=True):
        self.spans = InMemorySpanExporter()
        self.reader = InMemoryMetricReader()
        self.logs = InMemoryLogRecordExporter()
        self.tracer = TracerProvider() if traces else None
        if self.tracer:
            self.tracer.add_span_processor(SimpleSpanProcessor(self.spans))
        self.meter = MeterProvider(metric_readers=[self.reader]) if metrics else None
        self.logger = LoggerProvider() if logs else None
        if self.logger:
            self.logger.add_log_record_processor(SimpleLogRecordProcessor(self.logs))

    def providers(self):
        return self.tracer, self.meter, self.logger

    def operations(self, name, **labels):
        return [
            span
            for span in self.spans.get_finished_spans()
            if span.name == f"scheduler.{name}"
            and all(
                span.attributes.get(f"sjtu_skipper.{k}") == v for k, v in labels.items()
            )
        ]

    def metrics(self):
        data = self.reader.get_metrics_data()
        if data is None:
            return {}
        return {
            metric.name: metric.data.data_points
            for rm in data.resource_metrics
            for sm in rm.scope_metrics
            for metric in sm.metrics
        }

    def records(self):
        return [item.log_record for item in self.logs.get_finished_logs()]


def test_telemetry_scope_signals() -> None:
    signals = _Signals()
    service = TelemetryService(*signals.providers())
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

        spans = {span.name: span for span in signals.spans.get_finished_spans()}
        assert spans["custom.work"].kind is SpanKind.CLIENT
        assert spans["custom.work"].attributes["id"] == 1
        assert spans["custom.fail"].status.status_code is StatusCode.ERROR
        assert spans["custom.async"].status.status_code is StatusCode.ERROR

        metrics = signals.metrics()
        assert metrics["custom.calls"][0].value == 2
        assert metrics["custom.active"][0].value == 0
        assert metrics["custom.latency"][0].sum == pytest.approx(0.25)
        assert metrics["custom.queue"][0].value == 3

        (record,) = signals.records()
        assert record.event_name == "custom.warn"
        assert record.severity_number == SeverityNumber.WARN
        assert record.attributes["id"] == 1

        service.unregister_owner("custom")
        queue_len[0] = 99
        assert "custom.queue" not in signals.metrics()
    finally:
        service.shutdown()


_EVENT = "sjtu_skipper.task.outcome"
_OP_DURATION = "sjtu_skipper.scheduler.operation.duration"
_WAIT_DURATION = "sjtu_skipper.scheduler.wait.duration"
_POOL = "sjtu_skipper.scheduler.pool."
_ACTIVE = "sjtu_skipper.scheduler.active_steps"


@contextmanager
def _scheduler(tmp_path, service):
    completed = Event()

    def changed(snapshot):
        if snapshot.phases and all(
            phase.state == TaskState.COMPLETED for phase in snapshot.phases
        ):
            completed.set()

    engine = SchedulerEngine(tmp_path, on_state_change=changed)
    scope = service.scope("sjtu_skipper.scheduler", owner="telemetry")
    engine.attach_telemetry(scope)
    try:
        with user_context("u-trace"):
            yield engine, completed
    finally:
        engine.stop()
        engine.attach_telemetry(None)
        service.unregister_owner("telemetry")


@pytest.fixture
def signals():
    capture = _Signals()
    service = TelemetryService(*capture.providers())
    try:
        yield capture, service
    finally:
        service.shutdown()


@pytest.fixture
def scheduler(tmp_path, signals):
    capture, service = signals
    with _scheduler(tmp_path, service) as (engine, completed):
        yield engine, completed, capture


def _group(name, runner, **kwargs):
    return StepGroupSpec(name, (StepSpec(f"step-{name}", runner, **kwargs),))


def _gauges(metrics, name, label):
    values = {}
    for point in metrics[name]:
        assert set(point.attributes) == {label}
        key = point.attributes[label]
        assert key not in values
        values[key] = point.value
    return values


def _assert_pool(metrics, *, limit, used, waiting):
    for name, value in (("limit", limit), ("used", used), ("waiting", waiting)):
        assert _gauges(metrics, _POOL + name, "sjtu_skipper.pool") == value


def _assert_child(child, parent):
    assert child.context.trace_id == parent.context.trace_id
    assert child.parent.span_id == parent.context.span_id
    assert parent.start_time <= child.start_time <= child.end_time <= parent.end_time


def _assert_outcomes(capture, source, phase, expected, severity):
    events = [
        (span, event)
        for span in capture.spans.get_finished_spans()
        for event in span.events
        if event.name == _EVENT
    ]
    logs = capture.records()
    assert len(events) == len(logs) == len(expected)
    for (span, event), log, (outcome, reason) in zip(
        events, logs, expected, strict=True
    ):
        assert span.context == source.context
        assert log.event_name == log.body == _EVENT
        assert log.severity_number == severity
        assert log.trace_id == source.context.trace_id
        assert log.span_id == source.context.span_id
        assert dict(log.attributes) == dict(event.attributes)
        assert event.attributes["sjtu_skipper.phase"] == phase
        assert event.attributes["sjtu_skipper.outcome"] == outcome
        assert event.attributes["sjtu_skipper.reason"] == reason
    counts = Counter()
    for point in capture.metrics()[_EVENT + "s"]:
        attrs = dict(point.attributes)
        assert attrs.pop("sjtu_skipper.phase") == phase
        key = attrs.pop("sjtu_skipper.outcome"), attrs.pop("sjtu_skipper.reason")
        assert not attrs
        counts[key] += point.value
    assert counts == Counter(expected)


@pytest.mark.parametrize("pools", [("cpu",), ("cpu", "io")])
def test_scheduler_pool_wait(scheduler, pools):
    engine, completed, capture = scheduler
    entered, release, admitted = Event(), Event(), Event()
    quota = dict.fromkeys(pools, 1)
    idle = dict.fromkeys(pools, 0)
    scans = []
    for pool in pools:
        engine.register_pool("test", pool, pool, default_limit=1)

    def hold(ctx):
        entered.set()
        assert release.wait(5)

    def request(ctx):
        scans.append(ctx.group_id)
        return quota

    engine.create_phase(
        "lecture",
        "prepare",
        (
            _group("hold", hold, quota_fn=request),
            _group("next", lambda ctx: admitted.set(), quota_fn=request),
        ),
    )
    engine.start()
    try:
        assert entered.wait(5)
        for _ in range(3):
            engine.set_pool_limit("cpu", 1)
            before = len(scans)
            metrics = capture.metrics()
            assert len(scans) == before
            _assert_pool(metrics, limit=quota, used=quota, waiting=quota)
            assert _gauges(metrics, _ACTIVE, "sjtu_skipper.phase") == {"prepare": 1}
            assert not admitted.is_set()
            assert not capture.operations("wait", reason="pool")
    finally:
        release.set()
    assert completed.wait(5)
    assert admitted.is_set()
    assert not engine.snapshot().phases[0].meta.get("cancelled")
    (root,) = capture.operations("phase")
    (wait,) = capture.operations("wait", reason="pool")
    _assert_child(wait, root)
    assert wait.attributes["sjtu_skipper.group_id"] == "next"
    assert set(wait.attributes["sjtu_skipper.blocking_pools"]) == set(pools)
    metrics = capture.metrics()
    _assert_pool(metrics, limit=quota, used=idle, waiting=idle)
    assert _gauges(metrics, _ACTIVE, "sjtu_skipper.phase") == {"prepare": 0}
    (point,) = [
        p
        for p in metrics[_WAIT_DURATION]
        if p.attributes["sjtu_skipper.reason"] == "pool"
    ]
    assert point.count == 1 and point.sum > 0
    assert dict(point.attributes) == {
        "sjtu_skipper.phase": "prepare",
        "sjtu_skipper.scope_kind": "class",
        "sjtu_skipper.reason": "pool",
    }
    engine.unregister_pools("test")
    assert not any(name.startswith(_POOL) for name in capture.metrics())


def test_scheduler_operations(scheduler, tmp_path):
    engine, completed, capture = scheduler
    contexts = {}
    engine.register_pool("test", "cpu", "CPU", default_limit=2)

    def observe(name):
        contexts[name] = current_task(), trace.get_current_span().get_span_context()

    def run(ctx: StepContext):
        observe("runner")
        ctx.report_outcome(StepOutcome.RETRY, reason="timeout")
        ctx.report_outcome(StepOutcome.SKIP, reason="provider_error")
        ctx.report_outcome(StepOutcome.WARNING, reason="review_incomplete")
        ctx.workspace.path("result").write_bytes(b"42")

    def factory(record):
        observe("factory")
        return (
            _group("work", run, writes=("result",), quota_fn=lambda ctx: {"cpu": 2}),
        )

    engine.register_phase_factory(
        "note",
        factory,
        prepare=lambda record, ctx: observe("prepare"),
        on_initialized=lambda record: observe("callback"),
    )
    with capture.tracer.get_tracer("caller").start_as_current_span("request") as caller:
        engine.create_phase("lecture", "note")
        engine.start()
        assert completed.wait(5)
        assert trace.get_current_span() is caller
        assert current_task() is None
    assert (
        PhaseWorkspace(tmp_path, "lecture", "note").resolve("result").read_bytes()
        == b"42"
    )
    (root,) = capture.operations("phase")
    assert root.parent is None
    assert root.context.trace_id != caller.get_span_context().trace_id
    assert root.attributes["sjtu_skipper.user_id"] == "u-trace"
    assert root.attributes["sjtu_skipper.scope_kind"] == "class"
    assert root.attributes["sjtu_skipper.scope_id"] == "lecture"
    assert root.attributes["sjtu_skipper.class_id"] == "lecture"
    assert root.attributes["sjtu_skipper.phase"] == "note"
    assert not root.attributes.get("sjtu_skipper.resumed")
    (step,) = capture.operations("step")
    assert step.attributes["sjtu_skipper.step_id"] == "step-work"
    assert step.attributes["sjtu_skipper.group_id"] == "work"
    assert tuple(step.attributes["sjtu_skipper.quota"]) == ("cpu=2",)
    phase_wait, group_wait = capture.operations("wait", reason="queue")
    assert "sjtu_skipper.group_id" not in phase_wait.attributes
    assert group_wait.attributes["sjtu_skipper.group_id"] == "work"
    _assert_child(phase_wait, root)
    _assert_child(group_wait, root)
    (init,) = capture.operations("initialize")
    for name in ("prepare", "factory", "callback"):
        assert contexts[name] == ({"phase": "note"}, init.context)
    assert contexts["runner"] == ({"phase": "note"}, step.context)
    for name in ("initialize", "prepare", "step", "finalize", "commit"):
        (child,) = capture.operations(name)
        _assert_child(child, step if name == "commit" else root)
        assert child.attributes["sjtu_skipper.outcome"] == "success"
    counts = Counter()
    for point in capture.metrics()[_OP_DURATION]:
        attrs = dict(point.attributes)
        counts[attrs.pop("sjtu_skipper.operation")] += point.count
        assert point.sum >= 0
        assert attrs == {
            "sjtu_skipper.phase": "note",
            "sjtu_skipper.scope_kind": "class",
            "sjtu_skipper.outcome": "success",
        }
    assert counts == Counter(
        ("phase", "initialize", "prepare", "step", "commit", "finalize")
    )
    _assert_outcomes(
        capture,
        step,
        "note",
        [
            ("retry", "timeout"),
            ("skip", "provider_error"),
            ("warning", "review_incomplete"),
        ],
        SeverityNumber.WARN,
    )


def _assert_failure_link(span, source):
    assert (
        span.attributes["sjtu_skipper.failure_trace_id"]
        == f"{source.context.trace_id:032x}"
    )
    assert (
        span.attributes["sjtu_skipper.failure_span_id"]
        == f"{source.context.span_id:016x}"
    )


@pytest.mark.parametrize(
    ("origin", "operation"),
    [
        ("initialization", "initialize"),
        ("admission", "phase"),
        ("workspace", "prepare"),
        ("cleanup", "finalize"),
    ],
)
def test_scheduler_fault_origin(scheduler, tmp_path, origin, operation):
    engine, completed, capture = scheduler
    ran = Event()

    def fail(_):
        raise LookupError("fault-3a61")

    @contextmanager
    def resource():
        yield
        raise LookupError("fault-3a61")

    def run(ctx):
        ran.set()
        ctx.resources.acquire("output", resource)

    engine.start()
    if origin == "initialization":
        engine.register_phase_factory("note", fail)
        engine.create_phase("lecture", "note")
    else:
        if origin == "workspace":
            # A regular file prevents the scheduler from creating the step directory.
            (tmp_path / "tmp").write_bytes(b"0")
        quota = fail if origin == "admission" else None
        engine.create_phase("lecture", "note", (_group("work", run, quota_fn=quota),))
    assert completed.wait(5)
    engine.stop()
    (phase,) = engine.snapshot().phases
    assert phase.meta["cancelled"]
    assert ran.is_set() == (origin == "cleanup")
    (root,) = capture.operations("phase")
    (source,) = capture.operations(operation)
    assert root.attributes["sjtu_skipper.outcome"] == "failed"
    assert root.attributes["sjtu_skipper.origin"] == origin
    assert root.attributes["error.type"] == (
        "NotADirectoryError" if origin == "workspace" else "LookupError"
    )
    assert source.status.status_code == StatusCode.ERROR
    _assert_failure_link(root, source)
    _assert_outcomes(
        capture, source, "note", [("failed", origin)], SeverityNumber.ERROR
    )


@pytest.mark.parametrize("origin", ["runner", "commit"])
def test_scheduler_first_failure(scheduler, origin):
    engine, completed, capture = scheduler
    entered, dependent = Event(), Event()
    sentinel = "payload-46adcf2e"

    def peer(ctx):
        entered.set()
        assert ctx.cancel_event.wait(5)
        raise subprocess.CalledProcessError(-9, [sentinel])

    def fail(ctx):
        assert entered.wait(5)
        if origin == "runner":
            raise ArithmeticError(sentinel)
        output = ctx.workspace.path("result")
        output.mkdir()
        (output / sentinel).symlink_to("unpublished")

    phase = engine.create_phase(
        "lecture",
        "prepare",
        (_group("peer", peer), _group("source", fail, writes=("result",))),
    )
    engine.create_phase(
        "lecture",
        "note",
        (_group("dependent", lambda ctx: dependent.set()),),
        depends_on=(PhaseDep(key=phase.key),),
    )
    engine.start()
    assert completed.wait(5)
    snapshot = engine.snapshot()
    assert not snapshot.phase_order and not dependent.is_set()
    assert all(p.meta["cancelled"] for p in snapshot.phases)
    assert snapshot.phases[0].meta["failed"]
    peer_group, failed_group = snapshot.phases[0].groups
    assert peer_group.steps[0].error is None
    assert failed_group.steps[0].error is not None
    assert len(capture.operations("phase")) == 2
    (root,) = capture.operations("phase", phase="prepare")
    (downstream,) = capture.operations("phase", phase="note")
    assert root.attributes["sjtu_skipper.outcome"] == "failed"
    assert root.attributes["sjtu_skipper.origin"] == origin
    assert root.attributes["sjtu_skipper.group_id"] == "source"
    assert root.attributes["sjtu_skipper.step_id"] == "step-source"
    assert root.status.status_code == StatusCode.ERROR
    assert downstream.attributes["sjtu_skipper.outcome"] == "dependency_cancelled"
    assert downstream.context.trace_id != root.context.trace_id
    (peer_span,) = capture.operations("step", group_id="peer")
    assert peer_span.attributes["sjtu_skipper.outcome"] == "peer_cancelled"
    (step,) = capture.operations("step", group_id="source")
    assert step.attributes["sjtu_skipper.outcome"] == "failed"
    if origin == "commit":
        (source,) = capture.operations("commit", group_id="source")
        _assert_child(source, step)
    else:
        source = step
    assert source.status.status_code == StatusCode.ERROR
    assert source.attributes["error.type"] == (
        "ValueError" if origin == "commit" else "ArithmeticError"
    )
    for span in (root, peer_span, downstream):
        _assert_failure_link(span, source)
    _assert_outcomes(
        capture, source, "prepare", [("failed", origin)], SeverityNumber.ERROR
    )
    for span in capture.spans.get_finished_spans():
        assert sentinel not in span.to_json()
    assert sentinel not in repr(dict(capture.records()[0].attributes))


def test_scheduler_wait_transitions(scheduler):
    engine, completed, capture = scheduler
    entered, release, ran = Event(), Event(), Event()
    engine.register_pool("test", "cpu", "CPU", default_limit=1)

    def hold(ctx):
        entered.set()
        assert release.wait(5)

    def quota(ctx):
        return {"cpu": 1}

    last = _group("last", lambda ctx: ran.set(), quota_fn=quota)
    last.depends_on = ("first",)
    engine.create_phase(
        "lecture", "note", (_group("first", hold, quota_fn=quota), last)
    )
    engine.create_phase("other", "note", (_group("waiting", hold, quota_fn=quota),))
    engine.start()
    try:
        assert entered.wait(5)
        _assert_pool(
            capture.metrics(), limit={"cpu": 1}, used={"cpu": 1}, waiting={"cpu": 1}
        )
        engine.cancel_phase("other", "note")
        _assert_pool(
            capture.metrics(), limit={"cpu": 1}, used={"cpu": 1}, waiting={"cpu": 0}
        )
        assert not ran.is_set()
    finally:
        release.set()
    assert completed.wait(5)
    assert ran.is_set()
    (cancelled,) = capture.operations("phase", scope_id="other", outcome="cancelled")
    (pool_wait,) = capture.operations("wait", reason="pool")
    _assert_child(pool_wait, cancelled)
    (root,) = capture.operations("phase", scope_id="lecture", outcome="success")
    queue, blocked = capture.operations("wait", group_id="last")
    assert queue.attributes["sjtu_skipper.reason"] == "queue"
    assert blocked.attributes["sjtu_skipper.reason"] == "group_dependency"
    assert queue.end_time <= blocked.start_time
    _assert_child(blocked, root)
    assert not capture.records()


@pytest.mark.parametrize("explicit", [False, True])
def test_scheduler_cancel(scheduler, explicit):
    engine, completed, capture = scheduler
    entered = Event()
    engine.register_pool("test", "cpu", "CPU", default_limit=1)

    def hold(ctx):
        entered.set()
        assert ctx.cancel_event.wait(5)

    group = _group("hold", hold, quota_fn=lambda ctx: {"cpu": 1})
    phase = engine.create_phase("lecture", "source", (group,))
    engine.create_phase(
        "lecture", "child", (group,), depends_on=(PhaseDep(key=phase.key),)
    )
    engine.start()
    assert entered.wait(5)
    error = "fault-9cde0" if explicit else None
    engine.cancel_phase("lecture", "source", error=error)
    engine.cancel_phase("lecture", "source", error=error)
    assert completed.wait(5)
    snapshot = engine.snapshot()
    assert not snapshot.phase_order
    assert all(p.meta["cancelled"] for p in snapshot.phases)
    assert bool(snapshot.phases[0].meta.get("failed")) == explicit
    assert snapshot.phases[0].groups[0].steps[0].error is None
    assert snapshot.pools[0]["used"] == 0
    (root,) = capture.operations("phase", phase="source")
    (child,) = capture.operations("phase", phase="child")
    (step,) = capture.operations("step")
    assert step.attributes["sjtu_skipper.outcome"] == "cancelled"
    assert step.status.status_code != StatusCode.ERROR
    assert child.attributes["sjtu_skipper.outcome"] == "dependency_cancelled"
    if explicit:
        assert root.attributes["sjtu_skipper.outcome"] == "failed"
        _assert_failure_link(child, root)
        _assert_outcomes(
            capture, root, "source", [("failed", "explicit")], SeverityNumber.ERROR
        )
    else:
        assert root.attributes["sjtu_skipper.outcome"] == "cancelled"
        assert root.status.status_code != StatusCode.ERROR
        assert not capture.records()
        assert _EVENT + "s" not in capture.metrics()


@pytest.mark.parametrize("reason", ["missing_pool", "pool", "factory"])
def test_scheduler_deadlock(scheduler, reason):
    engine, completed, capture = scheduler
    engine.register_pool("test", "cpu", "CPU", default_limit=1)
    ran = Event()
    pool = "unknown" if reason == "missing_pool" else "cpu"
    group = _group("work", lambda ctx: ran.set(), quota_fn=lambda ctx: {pool: 2})
    first = engine.create_phase(
        "lecture", "source", None if reason == "factory" else (group,)
    )
    engine.create_phase(
        "lecture", "child", (group,), depends_on=(PhaseDep(key=first.key),)
    )
    engine.start()
    assert completed.wait(5)
    engine.set_pool_limit("cpu", 2)
    assert not ran.is_set()
    snapshot = engine.snapshot()
    assert not snapshot.phase_order
    assert all(
        p.meta["cancelled"] and not p.meta.get("failed") for p in snapshot.phases
    )
    roots = capture.operations("phase")
    assert len(roots) == 2
    assert all(s.attributes["sjtu_skipper.outcome"] == "deadlock" for s in roots)
    assert all(s.status.status_code == StatusCode.ERROR for s in roots)
    (wait,) = capture.operations("wait", phase="source", reason=reason)
    if reason != "factory":
        assert list(wait.attributes["sjtu_skipper.blocking_pools"]) == [pool]
    assert len(capture.operations("wait", phase="child", reason="dependency")) == 1
    _assert_pool(
        capture.metrics(), limit={"cpu": 2}, used={"cpu": 0}, waiting={"cpu": 0}
    )
    (record,) = capture.records()
    (source,) = [root for root in roots if root.context.span_id == record.span_id]
    _assert_outcomes(
        capture,
        source,
        source.attributes["sjtu_skipper.phase"],
        [("deadlock", "deadlock")],
        SeverityNumber.ERROR,
    )


def test_scheduler_resume(tmp_path, signals):
    capture, service = signals
    entered = Event()

    def hold(ctx):
        entered.set()
        assert ctx.cancel_event.wait(5)

    with _scheduler(tmp_path, service) as (engine, _):
        engine.create_phase("lecture", "note", (_group("work", hold),))
        engine.start()
        assert entered.wait(5)
    assert engine.snapshot(user_id="u-trace").phases[0].state == TaskState.PENDING
    (interrupted,) = capture.operations("phase")
    assert interrupted.attributes["sjtu_skipper.outcome"] == "interrupted"
    (step,) = capture.operations("step")
    assert step.attributes["sjtu_skipper.outcome"] == "interrupted"
    state = (tmp_path / "scheduler_state.json").read_text()
    assert f"{interrupted.context.trace_id:032x}" not in state
    resumed = Event()
    with _scheduler(tmp_path, service) as (engine, completed):
        engine.register_phase_factory(
            "note", lambda record: (_group("work", lambda ctx: resumed.set()),)
        )
        engine.start()
        assert completed.wait(5) and resumed.is_set()
        assert not engine.snapshot().phases[0].meta.get("cancelled")
        engine.create_phase("lecture", "note", (), replace_completed=True)
        assert not engine.snapshot().phase_order
    first, second, replacement = capture.operations("phase")
    assert len({s.context.trace_id for s in (first, second, replacement)}) == 3
    assert second.attributes["sjtu_skipper.resumed"] is True
    assert not replacement.attributes.get("sjtu_skipper.resumed")
    assert all(
        s.attributes["sjtu_skipper.outcome"] == "success" for s in (second, replacement)
    )
    assert not capture.records()


@pytest.mark.parametrize("signal", ["metrics", "logs", "traces", "disabled"])
def test_scheduler_signals(tmp_path, signal):
    capture = _Signals(
        traces=signal == "traces", metrics=signal == "metrics", logs=signal == "logs"
    )
    service = TelemetryService(*capture.providers())
    tasks = []

    def report(ctx):
        tasks.append(current_task())
        ctx.report_outcome(StepOutcome.SKIP, reason="token_limit")
        ctx.workspace.path("result").write_bytes(b"42")

    try:
        with _scheduler(tmp_path, service) as (engine, completed):
            engine.create_phase(
                Scope(kind="course", id="course-9"),
                "note",
                (_group("work", report, writes=("result",)),),
            )
            engine.start()
            assert completed.wait(5)
            (phase,) = engine.snapshot().phases
            assert not phase.meta.get("cancelled")
            assert (
                PhaseWorkspace(tmp_path, phase.scope, "note")
                .resolve("result")
                .read_bytes()
                == b"42"
            )
            assert tasks == [{"phase": "note"}]
            assert len(capture.records()) == int(signal == "logs")
            assert len(capture.operations("phase")) == int(signal == "traces")
            if signal == "metrics":
                (point,) = capture.metrics()[_EVENT + "s"]
                assert point.value == 1
                assert dict(point.attributes) == {
                    "sjtu_skipper.phase": "note",
                    "sjtu_skipper.outcome": "skip",
                    "sjtu_skipper.reason": "token_limit",
                }
            elif signal == "logs":
                (record,) = capture.records()
                assert record.event_name == _EVENT
                assert record.severity_number == SeverityNumber.WARN
                assert record.attributes["sjtu_skipper.reason"] == "token_limit"
            elif signal == "traces":
                (root,) = capture.operations("phase")
                assert root.attributes["sjtu_skipper.scope_kind"] == "course"
                assert "sjtu_skipper.class_id" not in root.attributes
                (step,) = capture.operations("step")
                (event,) = step.events
                assert event.name == _EVENT
                assert event.attributes["sjtu_skipper.outcome"] == "skip"
    finally:
        service.shutdown()


def test_scheduler_hot_config(tmp_path):
    entered, release = Event(), Event()
    captures = []
    observations = []

    class LocalService(TelemetryService):
        @staticmethod
        def _build_providers(config):
            if not config.enabled:
                return None, None, None
            capture = _Signals(
                traces=config.traces, metrics=config.metrics, logs=config.logs
            )
            captures.append(capture)
            return capture.providers()

    service = LocalService()

    def observe():
        observations.append(len(captures))
        return [(1, {})]

    service.scope("test", owner="telemetry").observable_gauge("test.probe", observe)

    def hold(ctx):
        entered.set()
        assert release.wait(5)
        ctx.report_outcome(StepOutcome.WARNING, reason="review_incomplete")

    try:
        with _scheduler(tmp_path, service) as (engine, completed):
            engine.register_pool("test", "cpu", "CPU", default_limit=3)
            engine.create_phase(
                "lecture",
                "note",
                (_group("work", hold, quota_fn=lambda ctx: {"cpu": 2}),),
            )
            engine.start()
            try:
                assert entered.wait(5)
                for name in ("one", "two"):
                    config = TelemetryConfig(
                        enabled=True, service_name=name, traces=False, logs=True
                    )
                    service.reconfigure(config)
                    service.reconfigure(config)
                    observations.clear()
                    metrics = captures[-1].metrics()
                    assert observations == [len(captures)]
                    _assert_pool(
                        metrics, limit={"cpu": 3}, used={"cpu": 2}, waiting={"cpu": 0}
                    )
                    assert _gauges(metrics, _ACTIVE, "sjtu_skipper.phase") == {
                        "note": 1
                    }
                    if name == "one":
                        service.reconfigure(TelemetryConfig())
            finally:
                release.set()
            assert completed.wait(5)
            old, live = captures
            assert not old.records()
            (record,) = live.records()
            assert record.attributes["sjtu_skipper.outcome"] == "warning"
            metrics = live.metrics()
            (point,) = metrics[_EVENT + "s"]
            assert point.value == 1
            assert _gauges(metrics, _ACTIVE, "sjtu_skipper.phase") == {"note": 0}
            _assert_pool(metrics, limit={"cpu": 3}, used={"cpu": 0}, waiting={"cpu": 0})
        observations.clear()
        remaining = live.metrics()
        assert not observations
        assert "test.probe" not in remaining
        assert _ACTIVE not in remaining
        assert not any(name.startswith(_POOL) for name in remaining)
    finally:
        service.shutdown()


def test_platform_telemetry_yaml_and_no_user_settings(tmp_path: Path) -> None:
    yaml_file = tmp_path / "config.yaml"
    yaml_file.write_text(
        """
telemetry:
  enabled: false
  endpoint: "http://127.0.0.1:4318"
  service_name: "yaml-skipper"
  headers:
    Authorization: "Bearer yaml-secret"
  export_interval_seconds: 20
""",
        encoding="utf-8",
    )

    runtime = build_runtime(
        load_config(data_dir=tmp_path / "data", config_file=yaml_file),
        plugins=[SettingsPlugin(), TelemetryPlugin()],
    )
    runtime.start()
    try:
        settings = runtime.services.require("settings")
        telemetry = runtime.services.require("telemetry")
        # Telemetry settings MUST NOT appear in per-user SettingsService
        assert not any(s.key.startswith("telemetry.") for s in settings.specs())

        cfg = telemetry.config()
        assert cfg.service_name == "yaml-skipper"
        assert cfg.headers == {"Authorization": "Bearer yaml-secret"}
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
