from __future__ import annotations

import inspect
import json
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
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
    TaskState,
    UserSchedulerSnapshot,
)
from .workspace import PhaseWorkspace, StepWorkspace, coerce_scope


class SchedulerEngine:
    def __init__(
        self,
        data_dir: Path,
        on_state_change: Callable[[SchedulerStateSnapshot], None] | None = None,
        on_pool_registered: Callable[[PoolDefinition], None] | None = None,
        on_pool_unregistered: Callable[[str], None] | None = None,
        runtime: Any = None,
        on_error: Callable[..., None] | None = None,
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
        self._active: dict[
            tuple[PhaseKey, str],
            tuple[threading.Event, GroupChannel, list[StepWorkspace], threading.Event],
        ] = {}
        self._started = False
        self._workers: set[threading.Thread] = set()
        self._stopping = False
        if self._state_path.exists():
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            raw_order = raw.get("phase_order", {})
            if isinstance(raw_order, Mapping):
                for uid, items in raw_order.items():
                    valid_uid = validate_user_id(str(uid))
                    self._phase_order[valid_uid] = [
                        PhaseKey.model_validate(item) for item in items
                    ]
            elif isinstance(raw_order, list):
                for item in raw_order:
                    pkey = PhaseKey.model_validate(item)
                    self._phase_order.setdefault(pkey.user_id, []).append(pkey)
            self._phases = {
                record.key: record
                for record in (
                    PhaseRecord.model_validate(item)
                    for item in raw.get("phases", ())
                )
            }

    def _emit_error(self, message: str, *, user_id: str | None = None) -> None:
        if self._on_error is None:
            return
        sig = inspect.signature(self._on_error)
        if "user_id" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            self._on_error(message, user_id=user_id)
        elif len(sig.parameters) >= 2:
            self._on_error(message, user_id)
        else:
            with user_context(user_id) if user_id else user_context(None):
                self._on_error(message)

    def register_pool(
        self, owner: str, pool_id: str, title: str, *, default_limit: int
    ) -> PoolDefinition:
        definition = PoolDefinition(
            id=pool_id, title=title, default_limit=default_limit, owner=owner
        )
        with self._lock:
            self._pools[pool_id] = {
                **definition.model_dump(),
                "limit": max(1, default_limit),
                "used": 0,
            }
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
        for pool_id in removed:
            if self._on_pool_unregistered:
                self._on_pool_unregistered(pool_id)
        if removed:
            self._persist()
        return removed

    def set_pool_limit(self, pool_id: str, limit: int) -> None:
        with self._lock:
            self._pools[pool_id]["limit"] = max(1, limit)
        self._schedule()

    def list_pools(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(pool) for pool in self._pools.values()]

    def register_phase_factory(
        self,
        phase: str,
        factory: Callable,
        *,
        prepare: Callable | None = None,
        on_initialized: Callable | None = None,
    ) -> None:
        with self._lock:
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
                for phase, factory in self._factories.items()
                if getattr(factory, "__module__", "").startswith(f"plugins.{owner}.")
            ]
            for phase in removed:
                del self._factories[phase]
                self._preparers.pop(phase, None)
                self._initialized_callbacks.pop(phase, None)
            for key in list(self._specs):
                if key.phase in removed:
                    del self._specs[key]

    @staticmethod
    def _normalize_dep(
        uid: str,
        scope: Scope,
        dep: str | PhaseKey | PhaseDep | Mapping[str, Any],
    ) -> PhaseDep:
        if isinstance(dep, PhaseDep):
            normalized = dep
        elif isinstance(dep, str):
            normalized = PhaseDep(
                key=PhaseKey(user_id=uid, scope=scope, phase=dep), mode="hard"
            )
        elif isinstance(dep, PhaseKey):
            mode = "hard" if dep.scope == scope else "await"
            normalized = PhaseDep(key=dep, mode=mode)  # type: ignore[arg-type]
        elif isinstance(dep, Mapping):
            normalized = PhaseDep.model_validate(dep)
        else:
            raise TypeError(f"Unsupported phase dependency: {dep!r}")
        if normalized.key.user_id != uid:
            raise PermissionError("Cross-user phase dependencies are forbidden")
        return normalized

    def create_phase(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        groups: Sequence[StepGroupSpec] | None = None,
        *,
        user_id: str | None = None,
        scope_kind: str = "class",
        depends_on: Sequence[str | PhaseKey | PhaseDep | Mapping[str, Any]] = (),
        meta: dict[str, Any] | None = None,
        replace_completed: bool = False,
    ) -> PhaseRecord:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
        key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        normalized_deps = [
            self._normalize_dep(uid, scope, dep) for dep in depends_on
        ]
        if groups is not None:
            self._validate_group_dag(groups)
        with self._lock:
            existing = self._phases.get(key)
            if existing and (
                any(active_key == key for active_key, _ in self._active)
                or key in self._initializing
                or (
                    existing.state != TaskState.COMPLETED
                    and not any(
                        step.error for group in existing.groups for step in group.steps
                    )
                )
                or not replace_completed
            ):
                raise RuntimeError("phase already exists")
            downstream = self._hard_downstream(key) - {key}
            if existing is not None and any(
                (dep_rec := self._phases.get(d_key)) is not None
                and dep_rec.state != TaskState.COMPLETED
                for d_key in downstream
            ):
                raise RuntimeError("Cannot replace output used by an active phase")
            record = PhaseRecord(
                user_id=uid,
                scope=scope,
                phase=phase,
                depends_on=normalized_deps,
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
        for group in groups:
            if set(group.depends_on) - group_ids:
                raise ValueError("unknown group dependency")
        graph = {g.id: set(g.depends_on) for g in groups}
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
        import shutil

        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            for record in self._phases.values():
                if record.state == TaskState.COMPLETED:
                    continue
                initialization = record.meta.get("initialization")
                if initialization and initialization["state"] != TaskState.COMPLETED:
                    initialization["state"] = TaskState.PENDING
                    initialization.pop("error", None)
                    initialization.pop("progress", None)
                for group in record.groups:
                    if group.state == TaskState.RUNNING:
                        group.state = TaskState.PENDING
                        for step in group.steps:
                            step.state = TaskState.PENDING
                            step.meta.pop("progress", None)
                            step.error = None
                            step.quota = {}
                record.meta.pop("progress", None)
                record.state = TaskState.PENDING
            for pool in self._pools.values():
                pool["used"] = 0
            self._prune_completed_order_locked()
            shutil.rmtree(self.data_dir / "tmp", ignore_errors=True)
            self._stopping = False
            self._started = True
            self._persist_locked()
        self._schedule()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            active = tuple(self._active.values())
            initializing = tuple(self._initializing.values())
            self._started = False
            workers = tuple(self._workers)
            resources = tuple(self._resources.values())
        for event, channel, _workspaces, _done in active:
            event.set()
            channel.close_all()
        for event, _done in initializing:
            event.set()
        for resource in resources:
            resource.cancel_event.set()
        for worker in workers:
            worker.join()
        with self._lock:
            resources = tuple(self._resources.values())
            self._resources.clear()
        for resource in resources:
            resource.finish(success=False)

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
                if key in self._phases and self._phases[key].state != TaskState.COMPLETED
            ]
            if kept:
                next_order[uid] = kept
        self._phase_order = next_order

    def _dependency_unsatisfied_locked(self, dep: PhaseDep) -> bool:
        """Return True if *dep* is NOT yet satisfied for starting a downstream phase."""
        target = self._phases.get(dep.key)
        if target is None:
            # Missing hard dependency blocks; missing await dependency is treated as absent/terminal.
            return dep.mode == "hard"
        if target.state != TaskState.COMPLETED:
            return True
        if dep.mode == "hard" and (
            target.meta.get("cancelled") or target.meta.get("failed")
        ):
            return True
        return False

    def _try_admit_one_for_user_locked(
        self,
        uid: str,
        used: dict[str, int],
        blocked_by_user: dict[str, list[str]],
    ) -> bool:
        """Scan user *uid*'s ordered queue and admit at most ONE initialization or group."""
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
            if key not in self._specs:
                if any(
                    self._dependency_unsatisfied_locked(dep)
                    for dep in phase.depends_on
                ):
                    blocked.append(f"{label}: 前置阶段未完成")
                    continue
                factory = self._factories.get(key.phase)
                if factory is None:
                    blocked.append(f"{label}: 缺少阶段工厂")
                    continue
                event, done = CancellationEvent(), threading.Event()
                self._initializing[key] = (event, done)
                phase.state = TaskState.RUNNING
                if (
                    initialization
                    and initialization["state"] != TaskState.COMPLETED
                ):
                    initialization["state"] = TaskState.RUNNING
                self._persist_locked()
                self._launch(
                    key.user_id, self._initialize_phase, key, factory, event, done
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
                continue
            if any(
                self._dependency_unsatisfied_locked(dep)
                for dep in phase.depends_on
            ):
                blocked.append(f"{label}: 前置阶段未完成")
                continue

            specs = self._specs.get(key, {})
            for group in phase.groups:
                if group.state != TaskState.PENDING:
                    continue
                if any(step.error for step in group.steps):
                    blocked.extend(step.error for step in group.steps if step.error)
                    continue
                if not set(group.depends_on) <= {
                    g.id for g in phase.groups if g.state == TaskState.COMPLETED
                }:
                    blocked.append(f"{label}/{group.id}: 前置步骤组未完成")
                    continue
                spec = specs.get(group.id)
                if spec is None:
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
                                quotas[pool_id] = quotas.get(pool_id, 0) + max(
                                    0, amount
                                )
                            group.steps[len(contexts) - 1].quota = dict(quota)
                        except Exception as exc:  # noqa: BLE001
                            group.steps[len(contexts) - 1].error = str(exc)
                            break
                if any(step.error for step in group.steps):
                    channel.close_all()
                    blocked.extend(step.error for step in group.steps if step.error)
                    continue
                unavailable = [
                    f"{pool_id} 需要 {amount} 份，可用 {self._pools[pool_id]['limit'] - used.get(pool_id, 0)} 份"
                    if pool_id in self._pools
                    else f"资源池 {pool_id} 未注册"
                    for pool_id, amount in quotas.items()
                    if pool_id not in self._pools
                    or used.get(pool_id, 0) + amount > self._pools[pool_id]["limit"]
                ]
                if unavailable:
                    blocked.append(f"{label}/{group.id}: {'；'.join(unavailable)}")
                    channel.close_all()
                    continue
                try:
                    with user_context(key.user_id):
                        for workspace in workspaces:
                            workspace.prepare()
                except Exception as exc:  # noqa: BLE001
                    group.steps[workspaces.index(workspace)].error = str(exc)
                    for prepared in workspaces:
                        prepared.cleanup()
                    channel.close_all()
                    blocked.append(str(exc))
                    continue

                resources = self._resources.setdefault(key, PhaseResources())
                for context in contexts:
                    context.resources = resources
                for pool_id, amount in quotas.items():
                    used[pool_id] += amount
                    self._pools[pool_id]["used"] += amount
                for step, context, quota in zip(group.steps, contexts, step_quotas):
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
        errors_to_report: list[tuple[str, str]] = []
        abandoned: list[PhaseResources] = []
        with self._lock:
            if self._stopping or not self._started:
                return
            used = {pool_id: pool["used"] for pool_id, pool in self._pools.items()}
            for key, phase in self._phases.items():
                if (
                    not phase.groups
                    and key in self._specs
                    and key not in self._initializing
                    and key not in self._finalizing
                    and phase.state != TaskState.COMPLETED
                    and not phase.meta.get("initialization", {}).get("error")
                ):
                    phase.state = TaskState.COMPLETED

            blocked_by_user: dict[str, list[str]] = {}
            users = [uid for uid, q in self._phase_order.items() if q]
            if users:
                start_idx = self._rr_cursor % len(users)
                rotated_users = users[start_idx:] + users[:start_idx]
                self._rr_cursor = (start_idx + 1) % len(users)
                while True:
                    admitted_in_round = False
                    for uid in rotated_users:
                        if self._try_admit_one_for_user_locked(
                            uid, used, blocked_by_user
                        ):
                            admitted_in_round = True
                    if not admitted_in_round:
                        break

            self._prune_completed_order_locked()

            # Per-user deadlock detection when global pools have zero active work
            # and a user itself has no running/initializing phases.
            global_busy = bool(self._active or self._initializing)
            if not global_busy:
                for uid in list(self._phase_order):
                    unfinished = [
                        phase
                        for key, phase in self._phases.items()
                        if key.user_id == uid and phase.state != TaskState.COMPLETED
                    ]
                    if not unfinished:
                        continue
                    for key in list(self._resources):
                        if key.user_id == uid:
                            abandoned.append(self._resources.pop(key))
                    for phase in unfinished:
                        phase.meta["cancelled"] = True
                        phase.state = TaskState.COMPLETED
                        if "initialization" in phase.meta:
                            phase.meta["initialization"]["state"] = TaskState.COMPLETED
                        for group in phase.groups:
                            group.state = TaskState.COMPLETED
                            for step in group.steps:
                                step.state = TaskState.COMPLETED
                    self._phase_order.pop(uid, None)
                    reasons = blocked_by_user.get(uid, [])
                    detail = (
                        "；".join(dict.fromkeys(reasons))
                        or "所有待处理步骤组均无法启动"
                    )
                    errors_to_report.append(
                        (uid, f"调度无解，已取消全部未完成阶段：{detail}．")
                    )

            self._persist_locked()

        for resource in abandoned:
            try:
                resource.finish(success=False)
            except Exception as exc:  # noqa: BLE001
                if errors_to_report:
                    uid, msg = errors_to_report[-1]
                    errors_to_report[-1] = (uid, f"{msg}\n{exc}")
        for uid, msg in errors_to_report:
            self._emit_error(msg, user_id=uid)

    def _initialize_phase(
        self, key: PhaseKey, factory: Callable, event: CancellationEvent, done: threading.Event
    ) -> None:
        with self._lock:
            record = self._phases[key].model_copy(deep=True)
        initialization = record.meta.get("initialization")
        preparing = (
            initialization is not None
            and initialization["state"] != TaskState.COMPLETED
        )

        def report(field: str, value: Any) -> None:
            with self._lock:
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
        groups = None
        try:
            if preparing:
                self._preparers[key.phase](record, context)
            if not event.is_set():
                groups = tuple(factory(record))
                self._validate_group_dag(groups)
        except Exception as exc:  # noqa: BLE001
            if not event.is_set():
                error = str(exc)
        with self._lock:
            phase = self._phases[key]
            try:
                if not event.is_set() and groups is not None and error is None:
                    self._specs[key] = {group.id: group for group in groups}
                    if preparing:
                        state = phase.meta["initialization"]
                        phase.meta.update(record.meta)
                        phase.meta["initialization"] = state
                        phase.groups = self._group_records(groups)
                        callback = self._initialized_callbacks.get(key.phase)
                        if callback is not None:
                            callback(phase)
                        state["state"] = TaskState.COMPLETED
                if not phase.meta.get("cancelled"):
                    phase.state = TaskState.PENDING
                else:
                    phase.state = TaskState.COMPLETED
                    if "initialization" in phase.meta:
                        phase.meta["initialization"]["state"] = TaskState.COMPLETED
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            if error is not None:
                phase.meta.setdefault("initialization", {"state": TaskState.PENDING})[
                    "error"
                ] = error
            self._initializing.pop(key)
            self._persist_locked()
            done.set()
        if error is not None and not event.is_set():
            self.cancel_phase(
                key.scope, key.phase, user_id=key.user_id, error=error
            )
            return
        self._schedule()

    def _emit_progress_locked(self, progress: SchedulerProgress) -> None:
        if self._on_progress is not None:
            with user_context(progress.user_id):
                self._on_progress(progress)

    def _report_step_progress(
        self, key: PhaseKey, group_id: str, step: StepRecord, event: threading.Event, progress: Any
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
        scope_kind: str = "class",
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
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

    def update_phase_meta(
        self,
        scope_or_class_id: Scope | str,
        phase: str,
        updates: Mapping[str, Any] | Callable[[dict[str, Any]], None],
        *,
        user_id: str | None = None,
        scope_kind: str = "class",
        step_id: str | None = None,
        step_patch: Mapping[str, Any] | None = None,
    ) -> None:
        """Atomically update metadata on a live phase record (e.g. 7-step pipeline status) and broadcast."""
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
        key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            record = self._phases.get(key)
            if record is None or self._stopping:
                return
            if callable(updates):
                updates(record.meta)
            else:
                record.meta.update(updates)
            if step_id is not None and step_patch:
                for grp in record.groups:
                    for st in grp.steps:
                        if st.id == step_id:
                            st.meta.update(step_patch)
            self._persist_locked()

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

        def run(index: int, step: StepSpec, context: StepContext, workspace: StepWorkspace) -> None:
            with user_context(key.user_id):
                try:
                    step.runner(context)
                    if not event.is_set():
                        workspace.commit(step.writes)
                except Exception as exc:  # noqa: BLE001
                    killed_peer = (
                        event.is_set()
                        and isinstance(exc, subprocess.CalledProcessError)
                        and exc.returncode < 0
                    )
                    errors[index] = None if self._stopping or killed_peer else str(exc)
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
                zip(spec.steps, contexts, workspaces)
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
            for step, error in zip(group.steps, errors):
                step.state = group.state
                step.error = None if cancelled else error
            for pool_id, amount in quotas.items():
                self._pools[pool_id]["used"] -= amount
            others = any(g.state == TaskState.RUNNING for g in phase.groups)
            success = all(g.state == TaskState.COMPLETED for g in phase.groups)
            terminal = (
                success
                or cancelled
                or self._stopping
                or any(step.error for g in phase.groups for step in g.steps)
            )
            finalize = terminal and not others and key not in self._finalizing
            if finalize:
                self._finalizing.add(key)
                resources = self._resources[key]
        if finalize:
            try:
                resources.finish(
                    success=(
                        success
                        and not cancelled
                        and not self._stopping
                        and not resources.cancel_event.is_set()
                    )
                )
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    group.state = TaskState.PENDING
                    group.steps[0].state = TaskState.PENDING
                    group.steps[0].error = str(exc)
        with self._lock:
            if finalize:
                self._finalizing.remove(key)
                self._resources.pop(key)
            _, _, _, done = self._active.pop((key, record.id))
            failure = (
                next(
                    (
                        step.error
                        for item in phase.groups
                        for step in item.steps
                        if step.error
                    ),
                    None,
                )
                if finalize and not self._stopping
                else None
            )
            if (
                key not in self._finalizing
                and not any(active_key == key for active_key, _ in self._active)
                and all(g.state == TaskState.COMPLETED for g in phase.groups)
            ):
                phase.state = TaskState.COMPLETED
                self._prune_completed_order_locked()
            elif not any(g.state == TaskState.RUNNING for g in phase.groups):
                phase.state = TaskState.PENDING
            self._persist_locked()
            done.set()
        if failure is not None:
            self.cancel_phase(
                key.scope, key.phase, user_id=key.user_id, error=failure
            )
            return
        self._schedule()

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
                    dep.mode == "hard" and dep.key in keys
                    for dep in record.depends_on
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
        scope_kind: str = "class",
        error: str | None = None,
    ) -> PhaseRecord:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
        key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            record = self._phases[key]
            if record.meta.get("cancelled"):
                return record
            record.meta["cancelled"] = True
            if error is not None:
                record.meta["failed"] = True
                record.meta["error"] = error
            # Cascade cancellation ONLY along `hard` dependency edges (NEVER along `await` edges)
            cancelled_keys = {key}
            changed = True
            while changed:
                changed = False
                for p_key, pending in self._phases.items():
                    if (
                        p_key not in cancelled_keys
                        and p_key.user_id == uid
                        and pending.state == TaskState.PENDING
                        and any(
                            dep.mode == "hard" and dep.key in cancelled_keys
                            for dep in pending.depends_on
                        )
                    ):
                        pending.meta["cancelled"] = True
                        pending.state = TaskState.COMPLETED
                        if "initialization" in pending.meta:
                            pending.meta["initialization"]["state"] = (
                                TaskState.COMPLETED
                            )
                        for group in pending.groups:
                            group.state = TaskState.COMPLETED
                            for step in group.steps:
                                step.state = TaskState.COMPLETED
                        cancelled_keys.add(p_key)
                        changed = True

            if uid in self._phase_order:
                self._phase_order[uid] = [
                    item
                    for item in self._phase_order[uid]
                    if item not in cancelled_keys
                ]
                if not self._phase_order[uid]:
                    self._phase_order.pop(uid, None)
            active = [
                value
                for (active_key, _), value in self._active.items()
                if active_key == key
            ]
            resources = self._resources.get(key)
            initializing = self._initializing.get(key)
            self._persist_locked()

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
        with self._lock:
            for group in record.groups:
                group.state = TaskState.COMPLETED
                for step in group.steps:
                    step.state = TaskState.COMPLETED
            record.state = TaskState.COMPLETED
            if "initialization" in record.meta:
                record.meta["initialization"]["state"] = TaskState.COMPLETED
            self._prune_completed_order_locked()
            self._persist_locked()
        if error is not None:
            self._emit_error(error, user_id=uid)
        self._schedule()
        return record

    def reorder_phases(
        self,
        order: Sequence[PhaseKey | Mapping[str, Any]],
        *,
        user_id: str | None = None,
    ) -> UserSchedulerSnapshot:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        normalized: list[PhaseKey] = []
        for item in order:
            if isinstance(item, PhaseKey):
                pkey = item
            elif hasattr(item, "model_dump"):
                raw = item.model_dump(exclude_none=True)
                raw.setdefault("user_id", uid)
                pkey = PhaseKey.model_validate(raw)
            else:
                raw = dict(item)
                raw.setdefault("user_id", uid)
                pkey = PhaseKey.model_validate(raw)
            if pkey.user_id != uid:
                raise PermissionError("Cannot reorder another user's phases")
            normalized.append(pkey)

        with self._lock:
            expected = [
                key
                for key in self._phase_order.get(uid, ())
                if key in self._phases and self._phases[key].state != TaskState.COMPLETED
            ]
            if set(normalized) != set(expected) or len(normalized) != len(expected):
                raise ValueError("order must be a permutation of active phases")
            if normalized:
                self._phase_order[uid] = list(normalized)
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
        scope_kind: str = "class",
    ) -> None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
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
        scope_kind: str = "class",
    ) -> bytes | None:
        uid = validate_user_id(user_id) if user_id is not None else require_user_id()
        scope = coerce_scope(scope_or_class_id, scope_kind=scope_kind)
        target_key = PhaseKey(user_id=uid, scope=scope, phase=phase)
        with self._lock:
            workspaces = [
                ws
                for (key, _), (_, _, workspaces, _) in self._active.items()
                if key == target_key
                for ws in workspaces
                if ws.step_id == step_id
            ]
            for workspace in workspaces:
                result = workspace.read_draft(rel_path)
                if result is not None:
                    return result
        return None

    def snapshot(
        self, *, user_id: str | None = None
    ) -> UserSchedulerSnapshot:
        return self.user_snapshot(user_id)

    def global_snapshot(self) -> SchedulerStateSnapshot:
        with self._lock:
            return SchedulerStateSnapshot(
                pools=self.list_pools(),
                phase_order={
                    uid: list(keys) for uid, keys in self._phase_order.items()
                },
                phases=[
                    record.model_copy(deep=True) for record in self._phases.values()
                ],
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
        snapshot = SchedulerStateSnapshot(
            pools=self.list_pools(),
            phase_order={uid: list(keys) for uid, keys in self._phase_order.items()},
            phases=[record.model_copy(deep=True) for record in self._phases.values()],
        )
        temp = self._state_path.with_suffix(".tmp")
        temp.write_text(snapshot.model_dump_json(), encoding="utf-8")
        temp.replace(self._state_path)
        if self._on_state_change:
            self._on_state_change(snapshot)
