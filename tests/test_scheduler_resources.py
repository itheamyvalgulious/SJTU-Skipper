from __future__ import annotations

import threading
from contextlib import contextmanager

import pytest

from core.context import user_context
from core.scheduler import SchedulerEngine, StepGroupSpec, StepSpec, TaskState


@pytest.mark.parametrize(
    "terminal", ["success", "cancel", "failure", "shutdown", "exit_failure"]
)
@user_context("u-alice")
def test_phase_resources_close_on_every_terminal_path(tmp_path, terminal):
    entered, release, closed, complete = (threading.Event() for _ in range(4))
    exits, errors = [], []
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: errors.append(message)
    )
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == TaskState.COMPLETED
        else None
    )

    @contextmanager
    def resource():
        try:
            yield object()
            if terminal == "exit_failure":
                raise OSError("resource finalization failed")
        except RuntimeError:
            exits.append("aborted")
            raise
        else:
            exits.append("success")
        finally:
            # A separate thread must obtain the scheduler lock during resource exit.
            observed = threading.Event()
            probe = threading.Thread(
                target=lambda: (engine.snapshot(user_id="u-alice"), observed.set())
            )
            probe.start()
            assert observed.wait(1)
            probe.join()
            closed.set()

    def run(ctx):
        ctx.resources.acquire("shared", resource)
        entered.set()
        if terminal in {"cancel", "shutdown"}:
            ctx.cancel_event.wait(2)
        else:
            release.wait(2)
        if terminal == "failure":
            raise ValueError("step failed")

    engine.create_phase(
        "class", "arbitrary", (StepGroupSpec("work", (StepSpec("work", run),)),)
    )
    engine.start()
    try:
        assert entered.wait(2)
        if terminal == "cancel":
            engine.cancel_phase("class", "arbitrary")
        elif terminal == "shutdown":
            engine.stop()
        else:
            release.set()
            assert complete.wait(2)
        assert closed.wait(2)
    finally:
        release.set()
        engine.stop()
    if terminal == "exit_failure":
        assert len(errors) == 1
        assert engine.snapshot().phases[0].meta["cancelled"]
    else:
        assert exits == (["success"] if terminal == "success" else ["aborted"])
    assert engine._resources == {}


@user_context("u-alice")
def test_phase_resources_initialize_once_and_reset_for_rerun(tmp_path):
    starts, exits, values = [], [], []
    barrier = threading.Barrier(2)
    completed = threading.Event()
    expected_exits = 1
    engine = SchedulerEngine(tmp_path)
    engine._on_state_change = lambda state: (
        completed.set()
        if state.phases
        and state.phases[0].state == TaskState.COMPLETED
        and len(exits) == expected_exits
        else None
    )

    @contextmanager
    def resource():
        value = object()
        starts.append(value)
        try:
            yield value
        finally:
            exits.append(value)

    def run(ctx):
        barrier.wait(2)
        values.append(ctx.resources.acquire("shared", resource))

    groups = tuple(
        StepGroupSpec(str(index), (StepSpec(str(index), run),)) for index in range(2)
    )
    engine.create_phase("class", "arbitrary", groups)
    engine.start()
    try:
        assert completed.wait(2)
        assert len(starts) == 1
        assert values == [starts[0], starts[0]]
        assert exits == starts
        expected_exits = 2
        completed.clear()
        engine.create_phase("class", "arbitrary", groups, replace_completed=True)
        assert completed.wait(2)
        assert len(starts) == 2
        assert starts[0] is not starts[1]
        assert exits == starts
    finally:
        engine.stop()


@user_context("u-alice")
def test_cancel_interrupts_resource_finalization_before_phase_success(tmp_path):
    finalizing, closed = threading.Event(), threading.Event()
    engine = SchedulerEngine(tmp_path)

    @contextmanager
    def resource(resources):
        try:
            yield object()
            finalizing.set()
            assert resources.cancel_event.wait(2)
        finally:
            closed.set()

    def run(ctx):
        ctx.resources.acquire("shared", lambda: resource(ctx.resources))

    engine.create_phase(
        "class", "arbitrary", (StepGroupSpec("work", (StepSpec("work", run),)),)
    )
    engine.start()
    try:
        assert finalizing.wait(2)
        assert engine.snapshot().phases[0].state != TaskState.COMPLETED
        engine.cancel_phase("class", "arbitrary")
        assert closed.is_set()
        assert engine.snapshot().phases[0].meta["cancelled"]
    finally:
        engine.stop()


@user_context("u-alice")
def test_failed_phase_does_not_initialize_resources_for_pending_groups(tmp_path):
    ran_pending, finished = threading.Event(), threading.Event()
    errors, starts = [], []
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: (errors.append(message), finished.set())
    )
    engine.register_pool("test", "worker", "Worker", default_limit=1)

    @contextmanager
    def resource():
        starts.append(object())
        yield starts[-1]

    def fail(ctx):
        ctx.resources.acquire("shared", resource)
        raise ValueError("step failed")

    def pending(ctx):
        ctx.resources.acquire("shared", resource)
        ran_pending.set()

    engine.create_phase(
        "class",
        "arbitrary",
        (
            StepGroupSpec(
                "first", (StepSpec("first", fail, quota_fn=lambda ctx: {"worker": 1}),)
            ),
            StepGroupSpec(
                "pending",
                (StepSpec("pending", pending, quota_fn=lambda ctx: {"worker": 1}),),
            ),
        ),
    )
    engine.start()
    try:
        assert finished.wait(2)
        assert not ran_pending.is_set()
        assert len(starts) == 1
        assert len(errors) == 1
        assert engine.snapshot().phases[0].meta["cancelled"] is True
    finally:
        engine.stop()
