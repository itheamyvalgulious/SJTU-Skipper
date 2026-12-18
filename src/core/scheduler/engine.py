from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from collections.abc import Callable, Sequence
from contextlib import ExitStack, nullcontext
from contextvars import ContextVar
from functools import partial
from pathlib import Path
from typing import Any

from core.context import require_user_id, user_context, validate_user_id

from .channel import GroupChannel
from .models import (
    CancellationEvent,
    PhaseDep,
    PhaseKey,
    PhaseRecord,
    PhaseResources,
    PoolDefinition,
    PreparationContext,
    ProgressValue,
    SchedulerProgress,
    SchedulerStateSnapshot,
    Scope,
    StepContext,
    StepGroupRecord,
    StepGroupSpec,
    StepRecord,
    StepSpec,
    TaskState,
    UserSchedulerSnapshot,
)
from .telemetry import Operation, SchedulerTelemetry, task_context
from .workspace import PhaseWorkspace, StepWorkspace, coerce_scope

_factory_owner: ContextVar[str | None] = ContextVar("factory_owner", default=None)


def _error_text(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


def _is_prepare_complete_record(record: PhaseRecord) -> bool:
    """Compute prepare completion from step outcomes before compacting groups."""
    if record.phase != "prepare" or record.state != TaskState.COMPLETED:
        return False
    meta = record.meta
    if (
        meta.get("failed")
        or meta.get("cancelled")
        or meta.get("error")
        or (
            isinstance(meta.get("initialization"), dict)
            and meta["initialization"].get("error")
        )
    ):
        return False
    steps = [step for group in record.groups for step in group.steps]
    if not steps and isinstance(meta.get("prepared"), bool):
        return bool(meta["prepared"])
    if any(step.error for step in steps):
        return False

    def _ran(step: StepRecord) -> bool:
        return (
            step.state == TaskState.COMPLETED
            and not step.error
            and not step.meta.get("skipped")
        )

    services = meta.get("services") or ()
    for service, matcher in (
        ("stt", lambda sid: sid == "stt" or sid.startswith("stt_")),
        (
            "vlm",
            lambda sid: sid == "vlm" or sid == "live_vlm" or sid.startswith("vlm_"),
        ),
    ):
        matching = [step for step in steps if matcher(step.id)]
        if service in services and not matching:
            return False
        if any(not _ran(step) for step in matching):
            return False

    chunk_steps = [
        step
        for step in steps
        if step.id == "live_notes" or step.id.startswith("chunk_note")
    ]
    if meta.get("chunks_enabled") and not chunk_steps:
        return False
    if any(not _ran(step) for step in chunk_steps):
        return False
    return True


def _compact_completed_phase(record: PhaseRecord) -> bool:
    """Drop per-step execution history on finished phases while preserving state."""
    if record.state != TaskState.COMPLETED or not record.groups:
        return False
    if not record.meta.get("error"):
        first_error = next(
            (
                step.error
                for group in record.groups
                for step in group.steps
                if step.error
            ),
            None,
        )
        if first_error:
            record.meta["error"] = first_error
    if record.phase == "prepare" and "prepared" not in record.meta:
        record.meta["prepared"] = _is_prepare_complete_record(record)
    if record.phase == "prepare" and record.meta.get("prepared"):
        counts: dict[str, dict[str, int]] = {}
        for group in record.groups:
            for step in group.steps:
                stream = step.id.partition("_")[0]
                status = step.meta.get("result_status")
                if stream in ("stt", "vlm") and status:
                    totals = counts.setdefault(stream, {})
                    totals[status] = totals.get(status, 0) + 1
        if counts:
            record.meta["recognition"] = counts
    record.groups = []
    return True


class SchedulerEngine:
    def __init__(
        self,
        data_dir: Path,
        on_state_change: Callable[[SchedulerStateSnapshot], None] | None = None,
        on_pool_registered: Callable[[PoolDefinition], None] | None = None,
        on_pool_unregistered: Callable[[str], None] | None = None,
        runtime: Any = None,
        on_error: Callable[[str, str], None] | None = None,
        on_progress: Callable[[SchedulerProgress], None] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self._state_path = self.data_dir / "scheduler_state.json"
        self._on_state_change = on_state_change
        self._on_progress = on_progress
        self._on_pool_registered = on_pool_registered
        self._on_pool_unregistered = on_pool_unregistered
        self.runtime = runtime
        self._on_error = on_error
        self._lock = threading.RLock()
        self._lifecycle = threading.Lock()
        self._pool_usage: dict[str, int] = {}
        self._factory_owners: dict[str, str] = {}
        self._pools: dict[str, dict[str, Any]] = {}
        self._phase_order: dict[str, list[PhaseKey]] = {}
        self._rr_cursor: int = 0
        self._phases: dict[PhaseKey, PhaseRecord] = {}
        self._specs: dict[PhaseKey, dict[str, StepGroupSpec]] = {}
        self._factories: dict[str, Callable] = {}
        self._preparers: dict[str, Callable] = {}
        self._initialized_callbacks: dict[str, Callable] = {}
        self._initializing: dict[
            PhaseKey, tuple[CancellationEvent, threading.Event]
        ] = {}
        self._resources: dict[PhaseKey, PhaseResources] = {}
        self._finalizing: set[PhaseKey] = set()
        self._cancelling: dict[PhaseKey, tuple[threading.Thread, threading.Event]] = {}
        self._active: dict[
            tuple[PhaseKey, str],
            tuple[threading.Event, GroupChannel, list[StepWorkspace], threading.Event],
        ] = {}
        self._started = False
        self._workers: set[threading.Thread] = set()
        self._stopping = False
        self._observer: SchedulerTelemetry | None = None
        if self._state_path.exists():
            snapshot = SchedulerStateSnapshot.model_validate_json(
                self._state_path.read_bytes()
            )
            self._phase_order = snapshot.phase_order
            self._phases = {record.key: record for record in snapshot.phases}
            compacted = False
            for record in self._phases.values():
                if record.state == TaskState.COMPLETED:
                    compacted = _compact_completed_phase(record) or compacted
            if compacted:
                temp = self._state_path.with_suffix(".tmp")
                temp.write_text(
                    self._snapshot_locked().model_dump_json(), encoding="utf-8"
                )
                temp.replace(self._state_path)

    def attach_telemetry(self, scope: Any | None) -> None:
        with self._lock:
            if self._observer is not None:
                if self._observer.scope is scope:
                    return
                self._observer.detach()
            self._observer = SchedulerTelemetry(scope) if scope is not None else None
            if self._observer is not None:
                for pool_id in self._pools:
                    self._observe_pool(pool_id)
                if self._started:
                    for record in self._phases.values():
                        self._observer.begin(record, resumed=True)

    def _observe_pool(self, pool_id: str) -> None:
        if self._observer is not None:
            self._observer.pool(
                pool_id, self._pools[pool_id]["limit"], self._pool_usage.get(pool_id, 0)
            )

    def _operation(self, key: PhaseKey, name: str, **fields: Any):
        observer = self._observer
        if observer is None:
            return nullcontext()
        return observer.operation(key, name, **fields)

    def _finish(self, key: PhaseKey, outcome: str) -> None:
        if self._observer is not None:
            self._observer.finish(key, outcome)

    def _emit_error(self, message: str, *, user_id: str) -> None:
        if self._on_error is not None:
            with user_context(user_id):
                try:
                    self._on_error(message, user_id)
                except Exception:
                    logging.getLogger(__name__).exception("Error notification failed")

    def register_pool(
        self, owner: str, pool_id: str, title: str, *, default_limit: int
    ) -> PoolDefinition:
        registered_owner = _factory_owner.get()
        if registered_owner is not None and owner != registered_owner:
            raise ValueError("A plugin must register its own pool")
        definition = PoolDefinition(
            id=pool_id, title=title, default_limit=default_limit, owner=owner
        )
        with self._lock:
            previous = self._pools.get(pool_id)
            if previous is not None and previous["owner"] != owner:
                raise ValueError(f"Pool {pool_id!r} already has an owner")
            self._pools[pool_id] = {
                **definition.model_dump(),
                "limit": previous["limit"] if previous else max(1, default_limit),
            }
            self._observe_pool(pool_id)
        if self._on_pool_registered:
            self._on_pool_registered(definition)
        self._persist()
        return definition

    def unregister_pools(self, owner: str) -> list[str]:
        with self._lock:
            removed = [
                pool_id
                for pool_id, pool in self._pools.items()
                if pool["owner"] == owner
            ]
            for pool_id in removed:
                del self._pools[pool_id]
                if self._observer is not None:
                    self._observer.remove_pool(pool_id)
        for pool_id in removed:
            if self._on_pool_unregistered:
                self._on_pool_unregistered(pool_id)
        if removed:
            self._persist()
        return removed

    def set_pool_limit(self, pool_id: str, limit: int) -> None:
        with self._lock:
            self._pools[pool_id]["limit"] = max(1, limit)
            self._observe_pool(pool_id)
        self._schedule()

    def list_pools(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {**pool, "used": self._pool_usage.get(pool_id, 0)}
                for pool_id, pool in self._pools.items()
            ]

    def register_phase_factory(
        self,
        phase: str,
        factory: Callable,
        *,
        prepare: Callable | None = None,
        on_initialized: Callable | None = None,
    ) -> None:
        with self._lock:
            owner = _factory_owner.get()
            if owner is None:
                module = getattr(factory, "__module__", "")
                owner = module.split(".")[1] if module.startswith("plugins.") else ""
            if phase in self._factories and self._factory_owners[phase] != owner:
                raise ValueError(f"Phase {phase!r} already has an owner")
            self._factory_owners[phase] = owner
            self._preparers.pop(phase, None)
            self._initialized_callbacks.pop(phase, None)
            self._factories[phase] = factory
            if prepare is not None:
                self._preparers[phase] = prepare
            if on_initialized is not None:
                self._initialized_callbacks[phase] = on_initialized
        self._schedule()

    def unregister_phase_factories(self, owner: str) -> None:
        with self._lock:
            removed = [
                phase
                for phase, registered_owner in self._factory_owners.items()
                if registered_owner == owner
            ]
            for phase in removed:
                del self._factories[phase]
                del self._factory_owners[phase]
                self._preparers.pop(phase, None)
                self._initialized_callbacks.pop(phase, None)
            for key in list(self._specs):
                if key.phase in removed:
                    del self._specs[key]

    def create_phase(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        groups: Sequence[StepGroupSpec] | None = None,
        *,
        user_id: str | None = None,
        depends_on: Sequence[PhaseDep] = (),
        meta: dict[str, Any] | None = None,
        replace_completed: bool = False,
    ) -> PhaseRecord:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        if any(dep.key.user_id != uid for dep in depends_on):
            raise PermissionError("Cross-user phase dependencies are forbidden")
        if groups is not None:
            self._validate_group_dag(groups)
        with self._lock:
            existing = self._phases.get(key)
            if existing and (
                any(active_key == key for active_key, _ in self._active)
                or key in self._initializing
                or key in self._finalizing
                or key in self._cancelling
                or key in self._resources
                or (
                    existing.state != TaskState.COMPLETED
                    and not any(
                        step.error for group in existing.groups for step in group.steps
                    )
                )
                or not replace_completed
            ):
                raise RuntimeError("phase already exists")
            if existing is not None and any(
                self._phases[dep].state != TaskState.COMPLETED
                for dep in self._hard_downstream(key)
                if dep != key
            ):
                raise RuntimeError("Cannot replace output used by an active phase")
            record = PhaseRecord(
                user_id=uid,
                scope=scope,
                phase=phase,
                depends_on=list(depends_on),
                meta=dict(meta or {}),
                groups=self._group_records(groups or ()),
            )
            self._phases[key] = record
            user_queue = self._phase_order.setdefault(uid, [])
            if key not in user_queue:
                user_queue.append(key)
            if groups is None:
                record.meta["initialization"] = {"state": TaskState.PENDING}
                self._specs.pop(key, None)
            else:
                self._specs[key] = {g.id: g for g in groups}
            if self._observer is not None:
                self._observer.begin(record)
            self._persist_locked()
        self._schedule()
        return record

    @staticmethod
    def _group_records(groups: Sequence[StepGroupSpec]) -> list[StepGroupRecord]:
        return [
            StepGroupRecord(
                id=group.id,
                depends_on=list(group.depends_on),
                steps=[
                    StepRecord(
                        id=step.id,
                        reads=list(step.reads),
                        writes=list(step.writes),
                        meta=dict(step.meta),
                    )
                    for step in group.steps
                ],
            )
            for group in groups
        ]

    @staticmethod
    def _validate_group_dag(groups: Sequence[StepGroupSpec]) -> None:
        group_ids = {group.id for group in groups}
        if len(group_ids) != len(groups):
            raise ValueError("duplicate group id")
        graph = {}
        for group in groups:
            if len({step.id for step in group.steps}) != len(group.steps):
                raise ValueError("duplicate step id in group")
            dependencies = set(group.depends_on)
            if not dependencies <= group_ids:
                raise ValueError("unknown group dependency")
            graph[group.id] = dependencies
        visited: set[str] = set()
        active: set[str] = set()

        def visit(node: str) -> None:
            if node in active:
                raise ValueError("group dependency cycle")
            if node in visited:
                return
            active.add(node)
            for dep in graph[node]:
                visit(dep)
            active.remove(node)
            visited.add(node)

        for node in graph:
            visit(node)

    def start(self) -> None:
        with self._lifecycle, self._lock:
            if self._started:
                return
            self.data_dir.mkdir(parents=True, exist_ok=True)
            queued: set[PhaseKey] = set()
            order: dict[str, list[PhaseKey]] = {}
            for uid, keys in self._phase_order.items():
                for key in keys:
                    if key.user_id == uid and key in self._phases and key not in queued:
                        order.setdefault(uid, []).append(key)
                        queued.add(key)
            self._phase_order = order
            for key, record in self._phases.items():
                if record.state == TaskState.COMPLETED:
                    _compact_completed_phase(record)
                    continue
                if record.meta.get("cancelled"):
                    self._complete_cancelled(record)
                    self._finish(key, "cancelled")
                    continue
                if key not in queued:
                    self._phase_order.setdefault(key.user_id, []).append(key)
                initialization = record.meta.get("initialization")
                if initialization and initialization["state"] != TaskState.COMPLETED:
                    initialization["state"] = TaskState.PENDING
                    initialization.pop("error", None)
                    initialization.pop("progress", None)
                for group in record.groups:
                    if group.state != TaskState.COMPLETED:
                        group.state = TaskState.PENDING
                        for step in group.steps:
                            step.state = TaskState.PENDING
                            step.meta.pop("progress", None)
                            step.agent_session_id = None
                            step.error = None
                            step.quota = {}
                record.meta.pop("progress", None)
                record.state = TaskState.PENDING
                if self._observer is not None:
                    self._observer.begin(record, resumed=True)
            self._pool_usage.clear()
            for pool_id in self._pools:
                self._observe_pool(pool_id)
            self._prune_completed_order_locked()
            shutil.rmtree(self.data_dir / "tmp", ignore_errors=True)
            self._stopping = False
            self._started = True
            self._persist_locked()
        self._schedule()

    def stop(self) -> None:
        with self._lifecycle:
            self._stop()

    def _stop(self) -> None:
        with self._lock:
            self._stopping = True
            active = tuple(self._active.items())
            initializing = tuple(self._initializing.items())
            self._started = False
            workers = tuple(self._workers)
            cancellations = tuple(done for _, done in self._cancelling.values())
            resources = tuple(self._resources.items())
        for (key, _), (event, channel, _workspaces, _done) in active:
            with user_context(key.user_id):
                event.set()
                channel.close_all()
        for key, (event, _done) in initializing:
            with user_context(key.user_id):
                event.set()
        for key, resource in resources:
            with user_context(key.user_id):
                resource.cancel_event.set()
        for worker in workers:
            worker.join()
        for done in cancellations:
            done.wait()
        with self._lock:
            resources = tuple(self._resources.items())
            self._resources.clear()
        for key, resource in resources:
            with user_context(key.user_id):
                try:
                    self._finish_resources(key, resource, success=False)
                except Exception as exc:
                    logging.getLogger(__name__).exception("Phase cleanup failed")
                    self._emit_error(_error_text(exc), user_id=key.user_id)
        with self._lock:
            if self._observer is not None:
                self._observer.interrupt()

    def _finish_resources(
        self, key: PhaseKey, resources: PhaseResources, *, success: bool
    ) -> None:
        with self._operation(key, "finalize") as op:
            try:
                resources.finish(success=success)
            except Exception as exc:
                with self._lock:
                    if self._observer is not None and op is not None:
                        self._observer.fault(key, "cleanup", exc, op=op)
                raise
            finally:
                if op is not None and op.outcome == "success":
                    with self._lock:
                        if self._stopping:
                            op.outcome = "interrupted"
                        elif self._phases[key].meta.get("cancelled"):
                            op.outcome = "cancelled"

    def _launch(self, user_id: str, target: Callable, *args: Any) -> None:
        def run() -> None:
            try:
                with user_context(user_id):
                    target(*args)
            finally:
                with self._lock:
                    self._workers.discard(threading.current_thread())

        worker = threading.Thread(target=run)
        self._workers.add(worker)
        worker.start()

    def _prune_completed_order_locked(self) -> None:
        next_order: dict[str, list[PhaseKey]] = {}
        for uid, queue_keys in self._phase_order.items():
            kept = [
                key
                for key in queue_keys
                if key in self._phases
                and self._phases[key].state != TaskState.COMPLETED
            ]
            if kept:
                next_order[uid] = kept
        self._phase_order = next_order

    def _dependency_unsatisfied_locked(self, dep: PhaseDep) -> bool:
        """Return True if *dep* is NOT yet satisfied for starting a downstream phase."""
        target = self._phases.get(dep.key)
        if target is None:
            # Only a missing hard dependency blocks admission.
            return dep.mode == "hard"
        if target.state != TaskState.COMPLETED:
            return True
        return dep.mode == "hard" and bool(
            target.meta.get("cancelled") or target.meta.get("failed")
        )

    def _try_admit_one_for_user_locked(
        self,
        uid: str,
        blocked_by_user: dict[str, list[str]],
    ) -> bool:
        """Return whether one phase advanced in the user's queue."""
        observer = self._observer
        user_queue = self._phase_order.get(uid, [])
        blocked = blocked_by_user.setdefault(uid, [])
        for key in list(user_queue):
            phase = self._phases.get(key)
            if (
                phase is None
                or phase.state == TaskState.COMPLETED
                or phase.meta.get("cancelled")
                or key in self._finalizing
                or (
                    key in self._resources
                    and self._resources[key].cancel_event.is_set()
                )
            ):
                continue
            initialization = phase.meta.get("initialization", {})
            if initialization.get("error"):
                blocked.append(initialization["error"])
                continue
            if key in self._initializing:
                continue
            label = f"{key.scope.kind}:{key.scope.id}/{key.phase}"
            if any(
                self._dependency_unsatisfied_locked(dep) for dep in phase.depends_on
            ):
                if observer is not None:
                    observer.blocked(phase, "dependency")
                blocked.append(f"{label}: 前置阶段未完成")
                continue
            # An explicit empty graph needs no runner, even after a restart.
            if not phase.groups and (
                not initialization or initialization["state"] == TaskState.COMPLETED
            ):
                phase.state = TaskState.COMPLETED
                self._finish(key, "success")
                return True
            if key not in self._specs:
                # An unloaded factory can still have groups in flight.
                if any(active_key == key for active_key, _ in self._active):
                    continue
                factory = self._factories.get(key.phase)
                if factory is None:
                    if observer is not None:
                        observer.blocked(phase, "factory")
                    blocked.append(f"{label}: 缺少阶段工厂")
                    continue
                if observer is not None:
                    observer.clear_waits(key)
                event, done = CancellationEvent(), threading.Event()
                self._initializing[key] = (event, done)
                phase.state = TaskState.RUNNING
                if initialization and initialization["state"] != TaskState.COMPLETED:
                    initialization["state"] = TaskState.RUNNING
                self._persist_locked()
                self._launch(
                    key.user_id,
                    self._initialize_phase,
                    key,
                    factory,
                    self._preparers.get(key.phase),
                    self._initialized_callbacks.get(key.phase),
                    event,
                    done,
                )
                return True

            phase_errors = [
                step.error
                for group in phase.groups
                for step in group.steps
                if step.error
            ]
            if phase_errors:
                blocked.extend(phase_errors)
                continue
            if all(
                group.state == TaskState.COMPLETED for group in phase.groups
            ) and not any(active_key == key for active_key, _ in self._active):
                phase.state = TaskState.COMPLETED
                self._finish(key, "success")
                return True
            specs = self._specs[key]
            completed_groups = {
                g.id for g in phase.groups if g.state == TaskState.COMPLETED
            }
            for group in phase.groups:
                if group.state != TaskState.PENDING:
                    continue
                if not completed_groups.issuperset(group.depends_on):
                    if observer is not None:
                        observer.wait(key, group.id, "group_dependency")
                    blocked.append(f"{label}/{group.id}: 前置步骤组未完成")
                    continue
                spec = specs.get(group.id)
                if spec is None:
                    if observer is not None:
                        observer.wait(key, group.id, "factory")
                    blocked.append(f"{label}/{group.id}: 缺少步骤组执行器")
                    continue

                contexts: list[StepContext] = []
                event, channel = CancellationEvent(), GroupChannel()
                quotas: dict[str, int] = {}
                workspaces: list[StepWorkspace] = []
                step_quotas = []
                with user_context(key.user_id):
                    for step_spec in spec.steps:
                        workspace = StepWorkspace(
                            self.data_dir,
                            key.scope,
                            key.phase,
                            step_spec.id,
                            step_spec.reads,
                            user_id=key.user_id,
                        )
                        ctx = StepContext(
                            key.user_id,
                            key.scope,
                            key.phase,
                            step_spec.id,
                            group.id,
                            workspace,
                            channel,
                            event,
                            self.runtime,
                            observer=observer,
                        )
                        step_record = group.steps[len(contexts)]
                        ctx.progress_reporter = partial(
                            self._report_step_progress,
                            key,
                            group.id,
                            step_record,
                            event,
                        )
                        contexts.append(ctx)
                        workspaces.append(workspace)
                        try:
                            quota = (
                                step_spec.quota_fn(ctx) if step_spec.quota_fn else {}
                            )
                            step_quotas.append(dict(quota))
                            for pool_id, amount in quota.items():
                                if amount > 0:
                                    quotas[pool_id] = quotas.get(pool_id, 0) + amount
                            step_record.quota = dict(quota)
                        except Exception as exc:
                            if observer is not None:
                                observer.admit(key, group.id)
                                observer.fault(
                                    key,
                                    "admission",
                                    exc,
                                    group=group.id,
                                    step=step_spec.id,
                                )
                            logging.getLogger(__name__).exception(
                                "Step admission failed"
                            )
                            step_record.error = _error_text(exc)
                            break
                if any(step.error for step in group.steps):
                    channel.close_all()
                    blocked.extend(step.error for step in group.steps if step.error)
                    continue
                unavailable = {
                    pool_id: (
                        f"{pool_id} 需要 {amount} 份，"
                        f"可用 {self._pools[pool_id]['limit'] - self._pool_usage.get(pool_id, 0)} 份"
                        if pool_id in self._pools
                        else f"资源池 {pool_id} 未注册"
                    )
                    for pool_id, amount in quotas.items()
                    if pool_id not in self._pools
                    or self._pool_usage.get(pool_id, 0) + amount
                    > self._pools[pool_id]["limit"]
                }
                if unavailable:
                    if observer is not None:
                        missing = any(pool not in self._pools for pool in unavailable)
                        observer.wait(
                            key,
                            group.id,
                            "missing_pool" if missing else "pool",
                            unavailable.keys(),
                        )
                    blocked.append(
                        f"{label}/{group.id}: {'；'.join(unavailable.values())}"
                    )
                    channel.close_all()
                    continue
                if observer is not None:
                    observer.admit(key, group.id)
                with self._operation(key, "prepare", group_id=group.id) as op:
                    try:
                        with user_context(key.user_id):
                            for index, workspace in enumerate(workspaces):
                                workspace.prepare()
                    except Exception as exc:
                        if observer is not None:
                            observer.fault(
                                key,
                                "workspace",
                                exc,
                                op=op,
                                group=group.id,
                                step=group.steps[index].id,
                            )
                        logging.getLogger(__name__).exception(
                            "Workspace preparation failed"
                        )
                        group.steps[index].error = _error_text(exc)
                        for prepared in workspaces:
                            prepared.cleanup()
                        channel.close_all()
                        blocked.append(str(exc))
                        continue

                resources = self._resources.get(key)
                if resources is None:
                    self._resources[key] = resources = PhaseResources()
                for context in contexts:
                    context.resources = resources
                for pool_id, amount in quotas.items():
                    self._pool_usage[pool_id] = (
                        self._pool_usage.get(pool_id, 0) + amount
                    )
                if observer is not None:
                    observer.usage(quotas, self._pool_usage)
                for step, context, quota in zip(
                    group.steps, contexts, step_quotas, strict=True
                ):
                    context.quota = dict(quota)
                    step.quota = quota
                    step.error = None
                    step.state = TaskState.RUNNING
                group.state = TaskState.RUNNING
                phase.state = TaskState.RUNNING
                self._active[(key, group.id)] = (
                    event,
                    channel,
                    workspaces,
                    threading.Event(),
                )
                self._launch(
                    key.user_id,
                    self._run_group,
                    key,
                    group,
                    spec,
                    contexts,
                    workspaces,
                    quotas,
                    event,
                    channel,
                )
                return True
        return False

    def _schedule(self) -> None:
        errors_to_report: dict[str, str] = {}
        abandoned: list[tuple[str, Callable[[], None]]] = []
        with self._lock:
            if self._stopping or not self._started:
                return
            blocked_by_user: dict[str, list[str]] = {}
            users = [uid for uid, q in self._phase_order.items() if q]
            if users:
                start_idx = self._rr_cursor % len(users)
                rotated_users = users[start_idx:] + users[:start_idx]
                while True:
                    admitted_in_round = False
                    for index, uid in enumerate(rotated_users, start_idx):
                        if self._try_admit_one_for_user_locked(uid, blocked_by_user):
                            # A blocked scan must not consume another user's turn.
                            self._rr_cursor = index % len(users) + 1
                            admitted_in_round = True
                    if not admitted_in_round:
                        break

            self._prune_completed_order_locked()

            # Per-user deadlock detection when global pools have zero active work
            # and a user itself has no running/initializing phases.
            global_busy = bool(self._active or self._initializing or self._cancelling)
            if not global_busy:
                for uid in list(self._phase_order):
                    unfinished = [
                        phase
                        for key, phase in self._phases.items()
                        if key.user_id == uid and phase.state != TaskState.COMPLETED
                    ]
                    if not unfinished:
                        continue
                    logged = False
                    for phase in unfinished:
                        key = phase.key
                        observer = self._observer
                        outcome = "deadlock"
                        if observer is not None:
                            if observer.has_failure(key):
                                outcome = "failed"
                            else:
                                observer.fault(
                                    key, "deadlock", "deadlock", emit=not logged
                                )
                                logged = True
                        self._complete_cancelled(phase)
                        resource = self._resources.pop(key, None)
                        if resource is None:
                            self._finish(key, outcome)
                        else:
                            # Replacement can reuse this key during unlocked cleanup.
                            cleanup = partial(resource.finish, success=False)
                            if observer is not None:
                                cleanup = observer.abandon(key, outcome, cleanup)
                            abandoned.append((uid, cleanup))
                    self._phase_order.pop(uid, None)
                    reasons = blocked_by_user.get(uid, [])
                    detail = (
                        "；".join(dict.fromkeys(reasons))
                        or "所有待处理步骤组均无法启动"
                    )
                    errors_to_report[uid] = (
                        f"调度无解，已取消全部未完成阶段：{detail}．"
                    )

            self._persist_locked()

        for uid, cleanup in abandoned:
            with user_context(uid):
                try:
                    cleanup()
                except Exception as exc:
                    logging.getLogger(__name__).exception("Resource cleanup failed")
                    errors_to_report[uid] += f"\n{exc}"
        for uid, msg in errors_to_report.items():
            self._emit_error(msg, user_id=uid)

    def _initialize_phase(
        self,
        key: PhaseKey,
        factory: Callable,
        prepare: Callable | None,
        callback: Callable | None,
        event: CancellationEvent,
        done: threading.Event,
    ) -> None:
        with ExitStack() as work:
            work.enter_context(task_context(key.phase))
            op = work.enter_context(self._operation(key, "initialize"))
            error = self._initialize(
                key, factory, prepare, callback, event, done, work, op
            )
        if error is not None:
            self._emit_error(error, user_id=key.user_id)
        self._schedule()

    def _initialize(
        self,
        key: PhaseKey,
        factory: Callable,
        prepare: Callable | None,
        callback: Callable | None,
        event: CancellationEvent,
        done: threading.Event,
        work: ExitStack,
        op: Operation | None,
    ) -> str | None:
        with self._lock:
            record = self._phases[key].model_copy(deep=True)
        initialization = record.meta.get("initialization")
        preparing = (
            initialization is not None
            and initialization["state"] != TaskState.COMPLETED
        )

        def report(field: str, value: Any) -> None:
            with self._lock:
                if self._initializing.get(key) != (event, done):
                    return
                phase = self._phases[key]
                if event.is_set() or self._stopping or phase.meta.get("cancelled"):
                    return
                target = phase.meta["initialization"]
                if field == "progress":
                    value = ProgressValue.model_validate(value)
                    target[field] = value.model_dump(exclude_none=True)
                    self._emit_progress_locked(
                        SchedulerProgress(
                            user_id=key.user_id,
                            scope=key.scope,
                            phase=key.phase,
                            target="initialization",
                            progress=value,
                        )
                    )
                else:
                    target[field] = value
                    target.pop("progress", None)
                    self._persist_locked()

        context = PreparationContext(
            key.user_id,
            key.scope,
            key.phase,
            event,
            self.runtime,
            lambda progress: report("progress", progress),
            lambda stage: report("stage", stage),
        )
        error = None
        cause: Exception | str = "initialization"
        groups = None
        try:
            if preparing and prepare is not None and not event.is_set():
                prepare(record, context)
            if not event.is_set():
                groups = tuple(factory(record))
                self._validate_group_dag(groups)
        except Exception as exc:
            logging.getLogger(__name__).exception("Phase initialization failed")
            if not event.is_set():
                error = _error_text(exc)
                cause = exc
        installed = False
        try:
            with self._lock:
                phase = self._phases[key]
                if (
                    groups is not None
                    and error is None
                    and not event.is_set()
                    and not self._stopping
                    and not phase.meta.get("cancelled")
                    and self._factories.get(key.phase) is factory
                ):
                    specs = {group.id: group for group in groups}
                    if preparing:
                        state = phase.meta["initialization"]
                        phase.meta.update(record.meta)
                        phase.meta["initialization"] = state
                        phase.groups = self._group_records(groups)
                    else:
                        self._validate_restored_groups(phase, specs)
                    self._specs[key] = specs
                    installed = True
            # The callback can acquire a plugin lock and submit dependent work.
            # Keep the initialization slot until it returns, but release the scheduler lock.
            if (
                installed
                and preparing
                and callback is not None
                and not phase.meta.get("cancelled")
            ):
                callback(phase)
        except Exception as exc:
            logging.getLogger(__name__).exception("Phase registration failed")
            error = _error_text(exc)
            cause = exc
        with self._lock:
            self._initializing.pop(key)
            phase.state = TaskState.PENDING
            if phase.meta.get("cancelled") or (self._stopping and not installed):
                error = None
                if op is not None:
                    op.outcome = (
                        "cancelled" if phase.meta.get("cancelled") else "interrupted"
                    )
                if preparing:
                    phase.meta["initialization"]["state"] = TaskState.PENDING
            elif self._factories.get(key.phase) is not factory:
                error = "The phase factory changed during initialization"
            elif not installed and error is None:
                error = "Phase initialization stopped"
            elif installed and preparing:
                phase.meta["initialization"]["state"] = TaskState.COMPLETED
            if error is not None:
                self._specs.pop(key, None)
                phase.meta.setdefault("initialization", {})["error"] = error
                if self._observer is not None:
                    self._observer.fault(key, "initialization", cause, op=op)
            # Close the child before ending the root or admitting another worker.
            work.close()
            if error is not None:
                self._fail_locked(key, error)
            elif (
                installed
                and self._observer is not None
                and not phase.meta.get("cancelled")
            ):
                self._observer.blocked(phase, "queue")
            done.set()
            self._persist_locked()
        return error

    @staticmethod
    def _validate_restored_groups(
        phase: PhaseRecord, specs: dict[str, StepGroupSpec]
    ) -> None:
        # The factory receives a mutable copy. Compare with the saved record.
        if len(phase.groups) != len(specs):
            raise ValueError("The phase factory changed the saved task graph")
        for group in phase.groups:
            spec = specs.get(group.id)
            if (
                spec is None
                or set(group.depends_on) != set(spec.depends_on)
                or len(group.steps) != len(spec.steps)
                or any(
                    a.id != b.id for a, b in zip(group.steps, spec.steps, strict=True)
                )
            ):
                raise ValueError("The phase factory changed the saved task graph")

    def _emit_progress_locked(self, progress: SchedulerProgress) -> None:
        if self._on_progress is not None:
            with user_context(progress.user_id):
                try:
                    self._on_progress(progress)
                except Exception:
                    logging.getLogger(__name__).exception(
                        "Progress notification failed"
                    )

    def _report_step_progress(
        self,
        key: PhaseKey,
        group_id: str,
        step: StepRecord,
        event: threading.Event,
        progress: Any,
    ) -> None:
        with self._lock:
            phase = self._phases.get(key)
            if (
                phase is None
                or phase.meta.get("cancelled")
                or self._stopping
                or event.is_set()
                or step.state != TaskState.RUNNING
            ):
                return
            value = ProgressValue.model_validate(progress)
            step.meta["progress"] = value.model_dump(exclude_none=True)
            self._emit_progress_locked(
                SchedulerProgress(
                    user_id=key.user_id,
                    scope=key.scope,
                    phase=key.phase,
                    target="step",
                    group_id=group_id,
                    step_id=step.id,
                    progress=value,
                )
            )

    def report_phase_progress(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        name: str,
        progress: Any,
        *,
        user_id: str | None = None,
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        with self._lock:
            key = PhaseKey(user_id=uid, scope=scope, phase=phase)
            record = self._phases[key]
            resources = self._resources.get(key)
            if (
                record.meta.get("cancelled")
                or record.state == TaskState.COMPLETED
                or self._stopping
                or (resources is not None and resources.cancel_event.is_set())
            ):
                return
            value = ProgressValue.model_validate(progress)
            record.meta.setdefault("progress", {})[name] = value.model_dump(
                exclude_none=True
            )
            self._emit_progress_locked(
                SchedulerProgress(
                    user_id=uid,
                    scope=scope,
                    phase=phase,
                    target="phase",
                    name=name,
                    progress=value,
                )
            )

    def _step_fault(
        self,
        context: StepContext,
        key: PhaseKey,
        op: Operation | None,
        exc: Exception,
        commit: Operation | None = None,
    ) -> None:
        if op is None:
            return
        with self._lock:
            observer = self._observer
            if observer is None:
                return
            if (
                self._stopping
                or context.is_cancelled()
                or self._phases[key].meta.get("cancelled")
            ):
                observer.cancelled(key, op, stopping=self._stopping)
                if commit is not None:
                    observer.cancelled(key, commit, stopping=self._stopping)
                return
            observer.fault(
                key,
                "commit" if commit else "runner",
                exc,
                op=commit or op,
                group=context.group_id,
                step=context.step_id,
            )
            op.outcome = "failed"

    def _run_group(
        self,
        key: PhaseKey,
        record: StepGroupRecord,
        spec: StepGroupSpec,
        contexts: list[StepContext],
        workspaces: list[StepWorkspace],
        quotas: dict[str, int],
        event: threading.Event,
        channel: GroupChannel,
    ) -> None:
        errors: list[str | None] = [None] * len(spec.steps)

        def run(
            index: int, step: StepSpec, context: StepContext, workspace: StepWorkspace
        ) -> None:
            with (
                user_context(key.user_id),
                task_context(key.phase),
                self._operation(
                    key,
                    "step",
                    group_id=record.id,
                    step_id=step.id,
                    quota=context.quota,
                ) as op,
            ):
                try:
                    try:
                        step.runner(context)
                    except Exception as exc:
                        self._step_fault(context, key, op, exc)
                        raise
                    if not event.is_set():
                        with self._operation(
                            key, "commit", group_id=record.id, step_id=step.id
                        ) as commit:
                            try:
                                workspace.commit(step.writes)
                            except Exception as exc:
                                self._step_fault(context, key, op, exc, commit)
                                raise
                    if op is not None and (event.is_set() or self._stopping):
                        with self._lock:
                            if self._observer is not None:
                                self._observer.cancelled(
                                    key, op, stopping=self._stopping
                                )
                except Exception as exc:
                    logging.getLogger(__name__).exception("Step execution failed")
                    killed_peer = (
                        event.is_set()
                        and isinstance(exc, subprocess.CalledProcessError)
                        and exc.returncode < 0
                    )
                    errors[index] = (
                        None if self._stopping or killed_peer else _error_text(exc)
                    )
                    with self._lock:
                        active = [
                            value
                            for (active_key, _), value in self._active.items()
                            if active_key == key
                        ]
                    for cancel, channels, _workspaces, _done in active:
                        cancel.set()
                        channels.close_all()
                    if context.resources is not None:
                        context.resources.cancel_event.set()

        threads = [
            threading.Thread(target=run, args=(index, step, ctx, workspace))
            for index, (step, ctx, workspace) in enumerate(
                zip(spec.steps, contexts, workspaces, strict=True)
            )
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for workspace in workspaces:
            workspace.cleanup()
        channel.close_all()
        with self._lock:
            phase = self._phases[key]
            group = next(g for g in phase.groups if g.id == record.id)
            cancelled = phase.meta.get("cancelled", False)
            completed = cancelled or (not any(errors) and not self._stopping)
            group.state = TaskState.COMPLETED if completed else TaskState.PENDING
            for step, error, ctx in zip(group.steps, errors, contexts, strict=True):
                step.state = group.state
                step.error = None if cancelled else error
                if completed and not cancelled and ctx.result_status:
                    step.meta["result_status"] = ctx.result_status
            for pool_id, amount in quotas.items():
                self._pool_usage[pool_id] -= amount
                if not self._pool_usage[pool_id]:
                    del self._pool_usage[pool_id]
            if self._observer is not None:
                self._observer.usage(quotas, self._pool_usage)
            others = any(g.state == TaskState.RUNNING for g in phase.groups)
            success = all(g.state == TaskState.COMPLETED for g in phase.groups)
            terminal = (
                success
                or cancelled
                or self._stopping
                or any(step.error for g in phase.groups for step in g.steps)
            )
            finalize = terminal and not others and not cancelled
            if finalize:
                self._finalizing.add(key)
                resources = self._resources[key]
                if success:
                    # Other workers can save a snapshot during resource publication.
                    # Keep this group recoverable until publication succeeds.
                    group.state = TaskState.RUNNING
                    for step in group.steps:
                        step.state = TaskState.RUNNING
            else:
                self._active.pop((key, record.id))[3].set()
                if not others:
                    phase.state = TaskState.PENDING
                self._persist_locked()
        if not finalize:
            self._schedule()
            return

        failure = next(
            (step.error for g in phase.groups for step in g.steps if step.error), None
        )
        try:
            self._finish_resources(
                key,
                resources,
                success=(
                    success
                    and not self._stopping
                    and not resources.cancel_event.is_set()
                ),
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Step group failed")
            failure = failure or _error_text(exc)
        with self._lock:
            self._finalizing.remove(key)
            self._resources.pop(key)
            self._active.pop((key, record.id))[3].set()
            if phase.meta.get("cancelled"):
                # The caller completes cancellation after all workers exit.
                phase.state = TaskState.PENDING
            elif success and self._stopping:
                # Shutdown can interrupt publication after the runners return.
                # Do not unblock dependents until a subsequent run publishes output.
                group.state = TaskState.PENDING
                for step in group.steps:
                    step.state = TaskState.PENDING
                phase.state = TaskState.PENDING
            elif failure is not None:
                if group.steps and not any(
                    s.error for g in phase.groups for s in g.steps
                ):
                    group.steps[0].error = failure
                self._fail_locked(key, failure)
            elif success:
                group.state = TaskState.COMPLETED
                for step in group.steps:
                    step.state = TaskState.COMPLETED
                phase.state = TaskState.COMPLETED
                self._finish(key, "success")
                self._prune_completed_order_locked()
                _compact_completed_phase(phase)
            else:
                phase.state = TaskState.PENDING
            self._persist_locked()
        if failure is not None:
            self._emit_error(failure, user_id=key.user_id)
        self._schedule()

    @staticmethod
    def _complete_cancelled(record: PhaseRecord) -> None:
        record.meta["cancelled"] = True
        record.state = TaskState.COMPLETED
        if "initialization" in record.meta:
            record.meta["initialization"]["state"] = TaskState.COMPLETED
        for group in record.groups:
            group.state = TaskState.COMPLETED
            for step in group.steps:
                step.state = TaskState.COMPLETED
        _compact_completed_phase(record)

    def _fail_locked(self, key: PhaseKey, error: str) -> None:
        record = self._phases[key]
        record.meta.update(failed=True, error=error)
        self._complete_cancelled(record)
        self._cancel_dependents_locked(key)
        self._finish(key, "failed")
        self._prune_completed_order_locked()

    def _cancel_dependents_locked(self, key: PhaseKey) -> None:
        pending = [key]
        while pending:
            parent = pending.pop()
            for child, record in self._phases.items():
                if child.user_id != key.user_id or record.state != TaskState.PENDING:
                    continue
                if record.meta.get("cancelled"):
                    continue
                if any(d.mode == "hard" and d.key == parent for d in record.depends_on):
                    self._complete_cancelled(record)
                    if self._observer is not None:
                        self._observer.finish(child, "dependency_cancelled", parent=key)
                    pending.append(child)

    def _hard_downstream(self, root_key: PhaseKey) -> set[PhaseKey]:
        """Return all phases transitively depending on *root_key* via ``hard`` edges."""
        keys = {root_key}
        changed = True
        while changed:
            changed = False
            for candidate_key, record in self._phases.items():
                if candidate_key in keys or candidate_key.user_id != root_key.user_id:
                    continue
                if any(
                    dep.mode == "hard" and dep.key in keys for dep in record.depends_on
                ):
                    keys.add(candidate_key)
                    changed = True
        return keys

    def cancel_phase(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        *,
        user_id: str | None = None,
        error: str | None = None,
    ) -> PhaseRecord:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            record = self._phases[key]
            if record.state == TaskState.COMPLETED:
                return record
            pending = self._cancelling.get(key)
            if pending is None:
                self._cancelling[key] = (threading.current_thread(), threading.Event())
                record.meta["cancelled"] = True
        if pending is not None:
            owner, done = pending
            if owner is not threading.current_thread():
                done.wait()
            return record
        try:
            self._cancel_run(key, record, error)
        finally:
            with self._lock:
                self._cancelling.pop(key)[1].set()
        self._schedule()
        return record

    def _cancel_run(
        self, key: PhaseKey, record: PhaseRecord, error: str | None
    ) -> None:
        uid = key.user_id
        with self._lock:
            if error is not None:
                record.meta.update(failed=True, error=error)
                if self._observer is not None:
                    self._observer.fault(key, "explicit", "explicit")
            if self._observer is not None:
                self._observer.clear_waits(key)
            self._cancel_dependents_locked(key)
            self._prune_completed_order_locked()
            active = [
                value
                for (active_key, _), value in self._active.items()
                if active_key == key
            ]
            resources = self._resources.get(key)
            initializing = self._initializing.get(key)
            self._persist_locked()

        with user_context(uid):
            for event, channel, _workspaces, _done in active:
                event.set()
                channel.close_all()
            if resources is not None:
                resources.cancel_event.set()
            if initializing is not None:
                initializing[0].set()
                initializing[1].wait()
        for _event, _channel, _workspaces, done in active:
            done.wait()
        # Cancellation can occur between groups, when no worker owns finalization.
        with self._lock:
            if resources is not None and self._resources.get(key) is resources:
                del self._resources[key]
            else:
                resources = None
        if resources is not None:
            with user_context(uid):
                try:
                    self._finish_resources(key, resources, success=False)
                except Exception as exc:
                    logging.getLogger(__name__).exception("Phase cleanup failed")
                    error = f"{error}\n{exc}" if error is not None else str(exc)
        with self._lock:
            self._complete_cancelled(record)
            # An initialization callback can submit a dependent during cancellation.
            self._cancel_dependents_locked(key)
            self._finish(key, "failed" if error is not None else "cancelled")
            self._prune_completed_order_locked()
            self._persist_locked()
        if error is not None:
            self._emit_error(error, user_id=uid)

    def reorder_phases(
        self,
        order: Sequence[PhaseKey],
        *,
        user_id: str | None = None,
    ) -> UserSchedulerSnapshot:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        if any(key.user_id != uid for key in order):
            raise PermissionError("Cannot reorder another user's phases")

        with self._lock:
            expected = [
                key
                for key in self._phase_order.get(uid, ())
                if key in self._phases
                and self._phases[key].state != TaskState.COMPLETED
            ]
            if len(order) != len(expected) or set(order) != set(expected):
                raise ValueError("order must be a permutation of active phases")
            if order:
                self._phase_order[uid] = list(order)
            else:
                self._phase_order.pop(uid, None)
            self._persist_locked()
        self._schedule()
        return self.user_snapshot(uid)

    def clear_phase_output(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        *,
        user_id: str | None = None,
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        root_key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            keys = list(self._hard_downstream(root_key))
            if any(
                key in self._initializing
                or key in self._finalizing
                or any(active_key == key for active_key, _ in self._active)
                or (
                    self._phases.get(key)
                    and self._phases[key].state != TaskState.COMPLETED
                )
                for key in keys
            ):
                raise RuntimeError("cannot clear active phase output")
            for key in keys:
                PhaseWorkspace(
                    self.data_dir, key.scope, key.phase, user_id=key.user_id
                ).clear()
                self._phases.pop(key, None)
                self._specs.pop(key, None)
            if uid in self._phase_order:
                self._phase_order[uid] = [
                    k for k in self._phase_order[uid] if k not in keys
                ]
                if not self._phase_order[uid]:
                    self._phase_order.pop(uid, None)
            self._persist_locked()

    def read_draft(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        step_id: str,
        rel_path: str,
        *,
        user_id: str | None = None,
    ) -> bytes | None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id)
        target_key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            if not self._active:
                return None
            for (active_key, _), (_, _, workspaces, _) in self._active.items():
                if active_key != target_key:
                    continue
                for workspace in workspaces:
                    if workspace.step_id == step_id:
                        result = workspace.read_draft(rel_path)
                        if result is not None:
                            return result
        return None

    def snapshot(self, *, user_id: str | None = None) -> UserSchedulerSnapshot:
        return self.user_snapshot(user_id)

    def global_snapshot(self) -> SchedulerStateSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> SchedulerStateSnapshot:
        return SchedulerStateSnapshot(
            pools=self.list_pools(),
            phase_order={uid: list(keys) for uid, keys in self._phase_order.items()},
            phases=[record.model_copy(deep=True) for record in self._phases.values()],
        )

    def user_snapshot(self, user_id: str | None = None) -> UserSchedulerSnapshot:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        with self._lock:
            return UserSchedulerSnapshot(
                pools=self.list_pools(),
                phase_order=list(self._phase_order.get(uid, ())),
                phases=[
                    record.model_copy(deep=True)
                    for key, record in self._phases.items()
                    if key.user_id == uid
                ],
            )

    def _persist(self) -> None:
        with self._lock:
            self._persist_locked()

    def _persist_locked(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = self._snapshot_locked()
        temp = self._state_path.with_suffix(".tmp")
        temp.write_text(snapshot.model_dump_json(), encoding="utf-8")
        temp.replace(self._state_path)
        if self._on_state_change:
            try:
                self._on_state_change(snapshot)
            except Exception:
                logging.getLogger(__name__).exception("State notification failed")
