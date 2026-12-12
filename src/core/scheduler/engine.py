from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from .channel import GroupChannel
from .models import (
    CancellationEvent,
    PhaseKey,
    PhaseRecord,
    PhaseResources,
    PoolDefinition,
    PreparationContext,
    ProgressValue,
    SchedulerProgress,
    SchedulerStateSnapshot,
    StepContext,
    StepGroupRecord,
    StepGroupSpec,
    StepRecord,
    TaskState,
)
from .workspace import PhaseWorkspace, StepWorkspace


class SchedulerEngine:
    def __init__(
        self,
        data_dir: Path,
        on_state_change: Callable[[SchedulerStateSnapshot], None] | None = None,
        on_pool_registered: Callable[[PoolDefinition], None] | None = None,
        on_pool_unregistered: Callable[[str], None] | None = None,
        runtime: Any = None,
        on_error: Callable[[str], None] | None = None,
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
        self._phase_order: list[PhaseKey] = []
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
            self._phase_order = [
                PhaseKey.model_validate(item) for item in raw["phase_order"]
            ]
            self._phases = {
                PhaseKey(class_id=record.class_id, phase=record.phase): record
                for record in (
                    PhaseRecord.model_validate(item) for item in raw["phases"]
                )
            }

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

    def create_phase(
        self,
        class_id: str,
        phase: str,
        groups: Sequence[StepGroupSpec] | None = None,
        *,
        depends_on: Sequence[str] = (),
        meta: dict[str, Any] | None = None,
        replace_completed: bool = False,
    ) -> PhaseRecord:
        key = PhaseKey(class_id=class_id, phase=phase)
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
            if existing is not None:
                downstream = self._downstream(class_id, phase) - {phase}
                if any(
                    record.class_id == class_id
                    and record.phase in downstream
                    and record.state != TaskState.COMPLETED
                    for record in self._phases.values()
                ):
                    raise RuntimeError("Cannot replace output used by an active phase")
            record = PhaseRecord(
                class_id=class_id,
                phase=phase,
                depends_on=list(depends_on),
                meta=dict(meta or {}),
                groups=self._group_records(groups or ()),
            )
            self._phases[key] = record
            if key not in self._phase_order:
                self._phase_order.append(key)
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
        graph = {}
        for group in groups:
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
            self._phase_order = [
                key
                for key in self._phase_order
                if self._phases[key].state != TaskState.COMPLETED
            ]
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

    def _launch(self, target, *args) -> None:
        # Resource admission already limits concurrency. Do not queue admitted work.
        def run():
            try:
                target(*args)
            finally:
                with self._lock:
                    self._workers.discard(threading.current_thread())

        worker = threading.Thread(target=run)
        self._workers.add(worker)
        worker.start()

    def _dependencies_ready(self, key: PhaseKey, phase: PhaseRecord) -> bool:
        for name in phase.depends_on:
            dependency = self._phases.get(PhaseKey(class_id=key.class_id, phase=name))
            if (
                dependency is None
                or dependency.state != TaskState.COMPLETED
                or dependency.meta.get("cancelled")
            ):
                return False
        return True

    def _schedule(self) -> None:
        with self._lock:
            if self._stopping or not self._started:
                return
            used = {pool_id: pool["used"] for pool_id, pool in self._pools.items()}
            blocked = []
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
            for key in self._phase_order:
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
                if key not in self._specs:
                    if not self._dependencies_ready(key, phase):
                        blocked.append(f"{key.class_id}/{key.phase}")
                        continue
                    factory = self._factories.get(key.phase)
                    if factory is None:
                        blocked.append(f"{key.class_id}/{key.phase}")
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
                    self._launch(self._initialize_phase, key, factory, event, done)
                    continue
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
                if not self._dependencies_ready(key, phase):
                    blocked.append(f"{key.class_id}/{key.phase}: 前置阶段未完成")
                    continue
                specs = self._specs[key]
                completed_groups = {
                    g.id for g in phase.groups if g.state == TaskState.COMPLETED
                }
                for group in phase.groups:
                    if group.state != TaskState.PENDING:
                        continue
                    if not completed_groups.issuperset(group.depends_on):
                        blocked.append(
                            f"{key.class_id}/{key.phase}/{group.id}: 前置步骤组未完成"
                        )
                        continue
                    spec = specs.get(group.id)
                    if spec is None:
                        blocked.append(
                            f"{key.class_id}/{key.phase}/{group.id}: 缺少步骤组执行器"
                        )
                        continue
                    contexts: list[StepContext] = []

                    event, channel = CancellationEvent(), GroupChannel()
                    quotas: dict[str, int] = {}
                    workspaces: list[StepWorkspace] = []
                    step_quotas = []
                    for step_spec in spec.steps:
                        workspace = StepWorkspace(
                            self.data_dir,
                            key.class_id,
                            key.phase,
                            step_spec.id,
                            step_spec.reads,
                        )
                        ctx = StepContext(
                            key.class_id,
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
                            step_record.quota = dict(quota)
                        except Exception as exc:  # noqa: BLE001
                            step_record.error = str(exc)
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
                        blocked.append(
                            f"{key.class_id}/{key.phase}/{group.id}: {'；'.join(unavailable)}"
                        )
                        channel.close_all()
                        continue
                    try:
                        for index, workspace in enumerate(workspaces):
                            workspace.prepare()
                    except Exception as exc:  # noqa: BLE001
                        group.steps[index].error = str(exc)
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
            self._phase_order = [
                key
                for key in self._phase_order
                if self._phases[key].state != TaskState.COMPLETED
            ]
            unfinished = [
                phase
                for phase in self._phases.values()
                if phase.state != TaskState.COMPLETED
            ]
            if unfinished and not self._active and not self._initializing:
                abandoned = tuple(self._resources.values())
                self._resources.clear()
                for phase in unfinished:
                    phase.meta["cancelled"] = True
                    phase.state = TaskState.COMPLETED
                    if "initialization" in phase.meta:
                        phase.meta["initialization"]["state"] = TaskState.COMPLETED
                    for group in phase.groups:
                        group.state = TaskState.COMPLETED
                        for step in group.steps:
                            step.state = TaskState.COMPLETED
                self._phase_order.clear()
                detail = (
                    "；".join(dict.fromkeys(blocked)) or "所有待处理步骤组均无法启动"
                )
                message = f"调度无解，已取消全部未完成阶段：{detail}．"
            else:
                message = None
                abandoned = ()
            self._persist_locked()
        for resource in abandoned:
            try:
                resource.finish(success=False)
            except Exception as exc:  # noqa: BLE001
                message = f"{message}\n{exc}"
        if message is not None and self._on_error:
            self._on_error(message)

    def _initialize_phase(self, key, factory, event, done) -> None:
        with self._lock:
            record = self._phases[key].model_copy(deep=True)
        initialization = record.meta.get("initialization")
        preparing = (
            initialization is not None
            and initialization["state"] != TaskState.COMPLETED
        )

        def report(field, value):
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
                            class_id=key.class_id,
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
            key.class_id,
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
        self._schedule()

    def _emit_progress_locked(self, progress: SchedulerProgress) -> None:
        if self._on_progress is not None:
            self._on_progress(progress)

    def _report_step_progress(self, key, group_id, step, event, progress) -> None:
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
                    class_id=key.class_id,
                    phase=key.phase,
                    target="step",
                    group_id=group_id,
                    step_id=step.id,
                    progress=value,
                )
            )

    def report_phase_progress(self, class_id, phase, name, progress) -> None:
        with self._lock:
            key = PhaseKey(class_id=class_id, phase=phase)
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
                    class_id=class_id,
                    phase=phase,
                    target="phase",
                    name=name,
                    progress=value,
                )
            )

    def _run_group(
        self, key, record, spec, contexts, workspaces, quotas, event, channel
    ) -> None:
        errors: list[str | None] = [None] * len(spec.steps)

        def run(index, step, context, workspace) -> None:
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
                self._phase_order = [item for item in self._phase_order if item != key]
            elif not any(g.state == TaskState.RUNNING for g in phase.groups):
                phase.state = TaskState.PENDING
            self._persist_locked()
            done.set()
        if failure is not None:
            self.cancel_phase(key.class_id, key.phase, error=failure)
            return
        self._schedule()

    def cancel_phase(
        self, class_id: str, phase: str, *, error: str | None = None
    ) -> PhaseRecord:
        key = PhaseKey(class_id=class_id, phase=phase)
        with self._lock:
            record = self._phases[key]
            if record.meta.get("cancelled"):
                return record
            record.meta["cancelled"] = True
            cancelled = {phase}
            changed = True
            while changed:
                changed = False
                for pending in self._phases.values():
                    if (
                        pending.class_id == class_id
                        and pending.phase not in cancelled
                        and pending.state == TaskState.PENDING
                        and cancelled.intersection(pending.depends_on)
                    ):
                        pending.meta["cancelled"] = True
                        pending.state = TaskState.COMPLETED
                        for group in pending.groups:
                            group.state = TaskState.COMPLETED
                            for step in group.steps:
                                step.state = TaskState.COMPLETED
                        cancelled.add(pending.phase)
                        changed = True
            self._phase_order = [
                item
                for item in self._phase_order
                if item.class_id != class_id or item.phase not in cancelled
            ]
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
            self._phase_order = [item for item in self._phase_order if item != key]
            self._persist_locked()
        if error is not None and self._on_error:
            self._on_error(error)
        self._schedule()
        return record

    def reorder_phases(self, order: Sequence[PhaseKey]) -> SchedulerStateSnapshot:
        order = [PhaseKey(class_id=item.class_id, phase=item.phase) for item in order]
        with self._lock:
            expected = [
                key
                for key in self._phase_order
                if self._phases[key].state != TaskState.COMPLETED
            ]
            if set(order) != set(expected) or len(order) != len(expected):
                raise ValueError("order must be a permutation of active phases")
            self._phase_order = order
            self._persist_locked()
        self._schedule()
        return self.snapshot()

    def _downstream(self, class_id: str, phase: str) -> set[str]:
        names = {phase}
        changed = True
        while changed:
            changed = False
            for record in self._phases.values():
                if (
                    record.class_id == class_id
                    and record.phase not in names
                    and not names.isdisjoint(record.depends_on)
                ):
                    names.add(record.phase)
                    changed = True
        return names

    def clear_phase_output(self, class_id: str, phase: str) -> None:
        with self._lock:
            names = self._downstream(class_id, phase)
            keys = [PhaseKey(class_id=class_id, phase=name) for name in names]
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
                PhaseWorkspace(self.data_dir, key.class_id, key.phase).clear()
                self._phases.pop(key, None)
                self._specs.pop(key, None)
            self._phase_order = [key for key in self._phase_order if key not in keys]
            self._persist_locked()

    def read_draft(
        self, class_id: str, phase: str, step_id: str, rel_path: str
    ) -> bytes | None:
        with self._lock:
            if not self._active:
                return None
            key = PhaseKey(class_id=class_id, phase=phase)
            for (active_key, _), (_, _, workspaces, _) in self._active.items():
                if active_key != key:
                    continue
                for workspace in workspaces:
                    if workspace.step_id == step_id:
                        result = workspace.read_draft(rel_path)
                        if result is not None:
                            return result
        return None

    def snapshot(self) -> SchedulerStateSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> SchedulerStateSnapshot:
        return SchedulerStateSnapshot(
            pools=self.list_pools(),
            phase_order=list(self._phase_order),
            phases=[record.model_copy(deep=True) for record in self._phases.values()],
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
            self._on_state_change(snapshot)
