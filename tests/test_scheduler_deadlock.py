from __future__ import annotations

import threading

import pytest

from core.context import user_context
from core.scheduler import (
    PhaseDep,
    PhaseKey,
    PhaseWorkspace,
    SchedulerEngine,
    Scope,
    StepGroupSpec,
    StepSpec,
    TaskState,
)


def _dependency(class_id: str, phase: str) -> PhaseDep:
    return PhaseDep(
        key=PhaseKey(user_id="u-alice", scope=Scope(id=class_id), phase=phase)
    )


@pytest.mark.parametrize(
    "reason", ["quota", "missing_pool", "dependency", "factory", "runner"]
)
@user_context("u-alice")
def test_no_progress_cancels_all_unfinished_and_reports_once(tmp_path, reason):
    errors = []
    reported = threading.Event()

    def on_error(message, uid):
        errors.append(uid)
        reported.set()

    engine = SchedulerEngine(tmp_path, on_error=on_error)
    engine.register_pool("test", "resource", "Resource", default_limit=1)
    path = PhaseWorkspace(tmp_path, "first", "prepare").resolve("saved.txt")
    path.parent.mkdir(parents=True)
    path.write_text("preserved")

    def fail(ctx):
        raise RuntimeError("service failure")

    quota = {"unknown": 1} if reason == "missing_pool" else {"resource": 2}
    step = StepSpec(
        "work",
        fail if reason == "runner" else lambda ctx: pytest.fail("must not start"),
        quota_fn=(lambda ctx: {})
        if reason in {"dependency", "factory", "runner"}
        else lambda ctx: quota,
    )
    engine.create_phase(
        "first",
        "prepare",
        (StepGroupSpec("work", (step,)),),
        depends_on=(_dependency("first", "missing"),) if reason == "dependency" else (),
    )
    target = "first" if reason == "runner" else "second"
    engine.create_phase(
        target,
        "note",
        (StepGroupSpec("wait", (StepSpec("wait", lambda ctx: None),)),),
        depends_on=(_dependency(target, "prepare"),),
    )
    if reason == "factory":
        engine._specs.clear()
    engine.start()
    try:
        assert reported.wait(2)
        snapshot = engine.snapshot()
        assert snapshot.phase_order == []
        assert all(
            phase.state == TaskState.COMPLETED and phase.meta["cancelled"]
            for phase in snapshot.phases
        )
        assert all(
            step.state == TaskState.COMPLETED
            for phase in snapshot.phases
            for group in phase.groups
            for step in group.steps
        )
        assert path.read_text() == "preserved"
        engine.set_pool_limit("resource", 5)
        assert errors == ["u-alice"]
    finally:
        engine.stop()


@user_context("u-alice")
def test_running_group_prevents_false_deadlock(tmp_path):
    errors = []
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: errors.append(message)
    )
    engine.register_pool("test", "resource", "Resource", default_limit=1)
    gate, started, finished = threading.Event(), threading.Event(), threading.Event()

    def hold(ctx):
        started.set()
        gate.wait(2)

    engine.create_phase(
        "first",
        "prepare",
        (
            StepGroupSpec(
                "hold", (StepSpec("hold", hold, quota_fn=lambda ctx: {"resource": 1}),)
            ),
        ),
    )
    engine.create_phase(
        "second",
        "prepare",
        (
            StepGroupSpec(
                "next",
                (
                    StepSpec(
                        "next",
                        lambda ctx: finished.set(),
                        quota_fn=lambda ctx: {"resource": 1},
                    ),
                ),
            ),
        ),
    )
    engine.start()
    try:
        assert started.wait(2)
        assert not errors
        assert len(engine.snapshot().phase_order) == 2
        gate.set()
        assert finished.wait(2)
        assert not errors
    finally:
        gate.set()
        engine.stop()


@user_context("u-alice")
def test_empty_phase_completes_without_error(tmp_path):
    errors = []
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: errors.append(message)
    )
    engine.create_phase("class", "prepare", ())
    engine.start()
    try:
        assert engine.snapshot().phases[0].state == TaskState.COMPLETED
        assert not engine.snapshot().phase_order
        assert not errors
    finally:
        engine.stop()


@user_context("u-alice")
def test_empty_prerequisite_completes_before_earlier_dependent(tmp_path):
    errors, ran = [], threading.Event()
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: errors.append(message)
    )
    engine.create_phase(
        "class",
        "consumer",
        (StepGroupSpec("work", (StepSpec("work", lambda ctx: ran.set()),)),),
        depends_on=(_dependency("class", "source"),),
    )
    engine.create_phase("class", "source", ())
    engine.start()
    try:
        assert ran.wait(2)
        assert not errors
    finally:
        engine.stop()


@user_context("u-alice")
def test_dependent_created_after_cancel_does_not_run(tmp_path):
    errors, ran = [], threading.Event()
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: errors.append(message)
    )
    engine.create_phase("class", "source", ())
    engine.cancel_phase("class", "source")
    engine.start()
    try:
        engine.create_phase(
            "class",
            "consumer",
            (StepGroupSpec("work", (StepSpec("work", lambda ctx: ran.set()),)),),
            depends_on=(_dependency("class", "source"),),
        )
        assert not ran.is_set()
        phase = next(
            phase for phase in engine.snapshot().phases if phase.phase == "consumer"
        )
        assert phase.meta["cancelled"]
        assert len(errors) == 1
    finally:
        engine.stop()
