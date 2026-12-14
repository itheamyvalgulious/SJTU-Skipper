from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from opentelemetry import trace
from opentelemetry._logs import SeverityNumber
from opentelemetry.context import Context
from opentelemetry.trace import Span, StatusCode

from .models import PhaseKey, PhaseRecord, StepContext, StepOutcome, TaskState

_task: ContextVar[dict[str, str] | None] = ContextVar("scheduler_task", default=None)
_PREFIX = "sjtu_skipper."
_EVENT = "sjtu_skipper.task.outcome"


@contextmanager
def task_context(phase: str, stage: str | None = None) -> Generator[None]:
    task = {"phase": phase}
    if stage is not None:
        task["stage"] = stage
    token = _task.set(task)
    try:
        yield
    finally:
        _task.reset(token)


def current_task() -> dict[str, str] | None:
    return _task.get()


def _attributes(**fields: Any) -> dict[str, Any]:
    return {
        _PREFIX + name: value for name, value in fields.items() if value is not None
    }


def _identity(key: PhaseKey) -> dict[str, Any]:
    return _attributes(
        user_id=key.user_id,
        scope_kind=key.scope.kind,
        scope_id=key.scope.id,
        class_id=key.class_id,
        phase=key.phase,
    )


def _activate(span: Span):
    return trace.use_span(span, record_exception=False, set_status_on_exception=False)


@dataclass(slots=True)
class Operation:
    span: Span
    started: float = field(default_factory=monotonic)
    outcome: str = "success"


@dataclass(slots=True)
class _Wait:
    span: Span
    reason: str
    pools: set[str]
    started: float = field(default_factory=monotonic)


@dataclass(slots=True)
class _Run:
    root: Operation
    waits: dict[str | None, _Wait] = field(default_factory=dict)
    failure: dict[str, Any] | None = None


class SchedulerTelemetry:
    """The scheduler lock guards runs. Gauge callbacks use only the gauge lock."""

    def __init__(self, scope: Any) -> None:
        self.scope = scope
        self._runs: dict[PhaseKey, _Run] = {}
        self._gauge_lock = threading.Lock()
        self._limits: dict[str, int] = {}
        self._used: dict[str, int] = {}
        self._waiting: Counter[str] = Counter()
        self._active: Counter[str] = Counter()
        self._duration = scope.histogram(
            "sjtu_skipper.scheduler.operation.duration", unit="s"
        )
        self._wait_duration = scope.histogram(
            "sjtu_skipper.scheduler.wait.duration", unit="s"
        )
        self._outcomes = scope.counter("sjtu_skipper.task.outcomes")
        self.manim_duration = scope.histogram(
            "sjtu_skipper.manim.activity.duration", unit="s"
        )
        self.manim_cache = scope.counter("sjtu_skipper.manim.cache.lookups")
        for name, values in (
            ("limit", self._limits),
            ("used", self._used),
            ("waiting", self._waiting),
        ):
            scope.observable_gauge(
                f"sjtu_skipper.scheduler.pool.{name}",
                lambda values=values: self._pool_points(values),
            )
        scope.observable_gauge("sjtu_skipper.scheduler.active_steps", self._step_points)

    def _pool_points(
        self, values: Mapping[str, int]
    ) -> Iterable[tuple[int, dict[str, Any]]]:
        with self._gauge_lock:
            points = [(pool, values.get(pool, 0)) for pool in self._limits]
        for pool, value in points:
            yield value, _attributes(pool=pool)

    def _step_points(self) -> Iterable[tuple[int, dict[str, Any]]]:
        with self._gauge_lock:
            points = tuple(self._active.items())
        for phase, value in points:
            yield value, _attributes(phase=phase)

    def pool(self, pool: str, limit: int, used: int) -> None:
        with self._gauge_lock:
            self._limits[pool] = limit
            self._used[pool] = used

    def usage(self, quotas: Mapping[str, int], usage: Mapping[str, int]) -> None:
        with self._gauge_lock:
            for pool in quotas:
                if pool in self._limits:
                    self._used[pool] = usage.get(pool, 0)

    def remove_pool(self, pool: str) -> None:
        for key, run in self._runs.items():
            for group, wait in tuple(run.waits.items()):
                if pool in wait.pools:
                    self.admit(key, group)
        with self._gauge_lock:
            self._limits.pop(pool, None)
            self._used.pop(pool, None)
            self._waiting.pop(pool, None)

    def begin(self, record: PhaseRecord, *, resumed: bool = False) -> None:
        key = record.key
        if key in self._runs or record.state == TaskState.COMPLETED:
            return
        attrs = _identity(key)
        if resumed:
            attrs.update(_attributes(resumed=True))
        root = self.scope.start_span(
            "scheduler.phase", context=Context(), attributes=attrs
        )
        self._runs[key] = _Run(Operation(root))
        with self._gauge_lock:
            self._active.setdefault(key.phase, 0)
        self.blocked(record, "queue")

    def _child(self, run: _Run, key: PhaseKey, name: str, **fields: Any) -> Span:
        parent = run.root.span
        return self.scope.start_span(
            "scheduler." + name,
            context=trace.set_span_in_context(parent, Context()),
            attributes={**_identity(key), **_attributes(**fields)},
        )

    def blocked(self, record: PhaseRecord, reason: str) -> None:
        key = record.key
        if not record.groups:
            self.wait(key, None, reason)
        for group in record.groups:
            if group.state == TaskState.PENDING:
                self.wait(key, group.id, reason)

    def wait(
        self, key: PhaseKey, group: str | None, reason: str, pools: Iterable[str] = ()
    ) -> None:
        waits = self._runs[key].waits
        current = waits.get(group)
        if current is not None and current.reason != reason:
            self.admit(key, group)
            current = None
        if current is None:
            span = self._child(
                self._runs[key], key, "wait", group_id=group, reason=reason
            )
            waits[group] = current = _Wait(span, reason, set())
        if pools and current.pools != pools:
            blocked = set(pools)
            with self._gauge_lock:
                self._waiting.subtract(current.pools)
                current.pools = blocked.intersection(self._limits)
                self._waiting.update(current.pools)
            current.span.set_attribute(_PREFIX + "blocking_pools", sorted(blocked))

    def admit(self, key: PhaseKey, group: str | None) -> None:
        wait = self._runs[key].waits.pop(group, None)
        if wait is None:
            return
        if wait.pools:
            with self._gauge_lock:
                self._waiting.subtract(wait.pools)
        elapsed = monotonic() - wait.started
        wait.span.end()
        self._wait_duration.record(
            elapsed,
            _attributes(phase=key.phase, scope_kind=key.scope.kind, reason=wait.reason),
        )

    def clear_waits(self, key: PhaseKey) -> None:
        run = self._runs.get(key)
        if run is not None:
            for group in tuple(run.waits):
                self.admit(key, group)

    @contextmanager
    def operation(
        self, key: PhaseKey, name: str, **fields: Any
    ) -> Generator[Operation | None]:
        run = self._runs.get(key)
        if run is None:
            yield None
            return
        if name == "step":
            quota = fields.pop("quota")
            if quota:
                fields["quota"] = tuple(
                    f"{pool}={amount}" for pool, amount in quota.items()
                )
        if name == "commit":
            span = self.scope.start_span(
                "scheduler.commit",
                attributes={**_identity(key), **_attributes(**fields)},
            )
        else:
            span = self._child(run, key, name, **fields)
        op = Operation(span)
        if name == "step":
            with self._gauge_lock:
                self._active[key.phase] += 1
        try:
            with _activate(span):
                yield op
        finally:
            if name == "step":
                with self._gauge_lock:
                    if key.phase in self._active:
                        self._active[key.phase] -= 1
            self._end(key, name, op)

    def _end(self, key: PhaseKey, name: str, op: Operation) -> None:
        elapsed = monotonic() - op.started
        op.span.set_attribute(_PREFIX + "outcome", op.outcome)
        if op.outcome in ("failed", "deadlock"):
            op.span.set_status(StatusCode.ERROR)
        op.span.end()
        self._duration.record(
            elapsed,
            _attributes(
                phase=key.phase,
                scope_kind=key.scope.kind,
                operation=name,
                outcome=op.outcome,
            ),
        )

    def _emit(
        self,
        phase: str,
        outcome: str,
        reason: str,
        attributes: dict[str, Any],
        *,
        fault: bool,
    ) -> None:
        tags = _attributes(phase=phase, outcome=outcome, reason=reason)
        attributes.update(tags)
        trace.get_current_span().add_event(_EVENT, attributes)
        self._outcomes.add(1, tags)
        self.scope.emit_log(
            _EVENT,
            event_name=_EVENT,
            attributes=attributes,
            severity=SeverityNumber.ERROR if fault else SeverityNumber.WARN,
        )

    def report(self, ctx: StepContext, outcome: StepOutcome, reason: str) -> None:
        self._emit(
            ctx.phase,
            outcome.value,
            reason,
            _attributes(group_id=ctx.group_id, step_id=ctx.step_id),
            fault=False,
        )

    def fault(
        self,
        key: PhaseKey,
        origin: str,
        error: Exception | str,
        *,
        op: Operation | None = None,
        group: str | None = None,
        step: str | None = None,
        emit: bool = True,
    ) -> None:
        run = self._runs.get(key)
        if run is None:
            return
        source = op or run.root
        if run.failure is not None and source is run.root:
            return
        outcome = "deadlock" if origin == "deadlock" else "failed"
        details = _attributes(origin=origin, group_id=group, step_id=step)
        details["error.type"] = (
            error if isinstance(error, str) else type(error).__name__
        )
        source.outcome = outcome
        source.span.set_attributes(details)
        if run.failure is not None:
            self._link(source.span, run.failure)
            return
        context = source.span.get_span_context()
        if context.is_valid:
            details.update(
                _attributes(
                    failure_trace_id=trace.format_trace_id(context.trace_id),
                    failure_span_id=trace.format_span_id(context.span_id),
                )
            )
        run.failure = details
        run.root.span.set_attributes(details)
        if emit:
            with _activate(source.span):
                self._emit(key.phase, outcome, origin, dict(details), fault=True)

    def cancelled(self, key: PhaseKey, op: Operation, *, stopping: bool) -> None:
        run = self._runs.get(key)
        failure = run.failure if run is not None else None
        if stopping:
            op.outcome = "interrupted"
        elif failure and failure[_PREFIX + "origin"] != "explicit":
            op.outcome = "peer_cancelled"
            self._link(op.span, failure)
        else:
            op.outcome = "cancelled"

    @staticmethod
    def _link(span: Span, failure: dict[str, Any]) -> None:
        for name in ("failure_trace_id", "failure_span_id"):
            if _PREFIX + name in failure:
                span.set_attribute(_PREFIX + name, failure[_PREFIX + name])

    def abandon(
        self, key: PhaseKey, outcome: str, cleanup: Callable[[], None]
    ) -> Callable[[], None]:
        self.clear_waits(key)
        run = self._runs.pop(key)

        def finalize() -> None:
            op = Operation(self._child(run, key, "finalize"))
            try:
                with _activate(op.span):
                    cleanup()
            except Exception as exc:
                # The deadlock or admission fault already accounts for this run.
                op.outcome = "failed"
                op.span.set_attribute("error.type", type(exc).__name__)
                op.span.set_attribute(_PREFIX + "origin", "cleanup")
                raise
            finally:
                self._end(key, "finalize", op)
                self.finish(key, outcome, detached=run)

        return finalize

    def finish(
        self,
        key: PhaseKey,
        outcome: str,
        *,
        parent: PhaseKey | None = None,
        detached: _Run | None = None,
    ) -> None:
        run = detached
        if run is None:
            self.clear_waits(key)
            run = self._runs.pop(key, None)
        if run is None:
            return
        if parent is not None:
            cause = self._runs.get(parent)
            if cause and cause.failure:
                self._link(run.root.span, cause.failure)
        run.root.outcome = outcome
        self._end(key, "phase", run.root)

    def has_failure(self, key: PhaseKey) -> bool:
        run = self._runs.get(key)
        return run is not None and run.failure is not None

    def detach(self) -> None:
        self.interrupt()
        with self._gauge_lock:
            self._limits.clear()
            self._active.clear()

    def interrupt(self) -> None:
        for key in tuple(self._runs):
            self.finish(key, "interrupted")
