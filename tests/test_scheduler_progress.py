from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.context import user_context
from core.scheduler import SchedulerEngine, StepGroupSpec, StepSpec, TaskState


@user_context("u-alice")
def test_progress_uses_isolated_deltas_and_persists_at_completion(
    tmp_path, monkeypatch
):
    entered, report, reported, release, completed = (
        threading.Event() for _ in range(5)
    )
    contexts, updates, events = [], [], []
    payload = {"completed": 1, "total": 2, "unit": "frames"}

    def run(ctx):
        contexts.append(ctx)
        entered.set()
        assert report.wait(2)
        ctx.progress_reporter(payload)
        payload["completed"] = 2
        ctx.progress_reporter(payload)
        reported.set()
        assert release.wait(2)

    def state_changed(state):
        events.append(("state", state))
        if state.phases and state.phases[0].state == TaskState.COMPLETED:
            completed.set()

    def progress_changed(update):
        updates.append(update)
        events.append(("progress", update))

    engine = SchedulerEngine(
        tmp_path, on_state_change=state_changed, on_progress=progress_changed
    )
    engine.register_pool("test", "io", "IO", default_limit=1)
    engine.create_phase(
        "class",
        "prepare",
        [
            StepGroupSpec(
                "group", (StepSpec("step", run, quota_fn=lambda ctx: {"io": 1}),)
            )
        ],
    )
    engine.start()
    try:
        assert entered.wait(2)
        before = engine.snapshot()
        state_path = tmp_path / "scheduler_state.json"
        persisted = state_path.read_bytes()
        state_count = len(events)
        writes = []
        write_text = Path.write_text

        def record_write(path, *args, **kwargs):
            writes.append(path)
            return write_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", record_write)
        report.set()
        assert reported.wait(2)
        engine.report_phase_progress(
            "class",
            "prepare",
            "download",
            {"completed": 4, "total": 8, "unit": "bytes"},
        )
        assert writes == []
        assert state_path.read_bytes() == persisted
        assert [kind for kind, _ in events[state_count:]] == ["progress"] * 3
        assert [update.progress.completed for update in updates] == [1, 2, 4]
        assert updates[0].model_dump(exclude_none=True) == {
            "user_id": "u-alice",
            "scope": {"kind": "class", "id": "class"},
            "class_id": "class",
            "phase": "prepare",
            "target": "step",
            "group_id": "group",
            "step_id": "step",
            "progress": {"completed": 1, "total": 2, "unit": "frames"},
        }
        assert updates[2].target == "phase"
        assert updates[2].name == "download"
        with pytest.raises(ValidationError):
            updates[0].progress.completed = 99
        with pytest.raises(ValidationError):
            updates[0].phase = "other"
        assert "progress" not in before.phases[0].groups[0].steps[0].meta
        current = engine.snapshot()
        current.phases[0].groups[0].steps[0].meta["progress"]["completed"] = 99
        payload["completed"] = 99
        step = engine.snapshot().phases[0].groups[0].steps[0]
        assert step.meta["progress"]["completed"] == 2
        assert updates[0].progress.completed == 1
        assert contexts[0].quota == {"io": 1}
        contexts[0].quota["io"] = 99
        assert engine.snapshot().phases[0].groups[0].steps[0].quota == {"io": 1}
        release.set()
        assert completed.wait(2)
    finally:
        report.set()
        release.set()
        engine.stop()
    saved = json.loads(state_path.read_text())["phases"][0]
    assert saved["state"] == "completed"
    assert saved["groups"][0]["steps"][0]["meta"]["progress"]["completed"] == 2
    assert saved["meta"]["progress"]["download"]["completed"] == 4
    assert events.index(("progress", updates[-1])) < next(
        index
        for index, (kind, value) in enumerate(events)
        if kind == "state"
        and value.phases
        and value.phases[0].state == TaskState.COMPLETED
    )


@user_context("u-alice")
def test_initialization_progress_keeps_stage_checkpoints(tmp_path):
    entered, report, reported, change_stage, changed, release, completed = (
        threading.Event() for _ in range(7)
    )
    updates = []

    def prepare(record, ctx):
        ctx.set_stage("resolve")
        entered.set()
        assert report.wait(2)
        ctx.report_progress(1, 1, "sources")
        reported.set()
        assert change_stage.wait(2)
        ctx.set_stage("probe")
        changed.set()
        assert release.wait(2)
        ctx.report_progress(2, 2, "sources")

    engine = SchedulerEngine(
        tmp_path,
        on_progress=updates.append,
        on_state_change=lambda state: (
            completed.set()
            if state.phases and state.phases[0].state == TaskState.COMPLETED
            else None
        ),
    )
    engine.register_phase_factory("prepare", lambda record: (), prepare=prepare)
    engine.create_phase("class", "prepare")
    engine.start()
    state_path = tmp_path / "scheduler_state.json"
    try:
        assert entered.wait(2)
        before = engine.snapshot()
        persisted = state_path.read_bytes()
        report.set()
        assert reported.wait(2)
        assert state_path.read_bytes() == persisted
        assert updates[0].target == "initialization"
        assert updates[0].progress.completed == 1
        assert "progress" not in before.phases[0].meta["initialization"]
        initialization = engine.snapshot().phases[0].meta["initialization"]
        assert initialization["progress"]["completed"] == 1
        change_stage.set()
        assert changed.wait(2)
        stage = json.loads(state_path.read_text())["phases"][0]["meta"][
            "initialization"
        ]
        assert stage["stage"] == "probe"
        assert "progress" not in stage
        release.set()
        assert completed.wait(2)
    finally:
        report.set()
        change_stage.set()
        release.set()
        engine.stop()
    saved = json.loads(state_path.read_text())["phases"][0]["meta"]["initialization"]
    assert saved["state"] == "completed"
    assert saved["progress"]["completed"] == 2
    assert [update.progress.completed for update in updates] == [1, 2]


@user_context("u-alice")
def test_cancellation_rejects_late_step_and_download_progress(tmp_path):
    entered = threading.Event()
    updates, contexts = [], []

    def run(ctx):
        contexts.append(ctx)
        ctx.report_progress(1, 2, "frames")
        entered.set()
        assert ctx.cancel_event.wait(2)
        ctx.progress_reporter({"completed": 2, "total": 2, "unit": "frames"})
        engine.report_phase_progress("class", "prepare", "download", {"completed": 99})

    engine = SchedulerEngine(tmp_path, on_progress=updates.append)
    engine.create_phase(
        "class", "prepare", [StepGroupSpec("group", (StepSpec("step", run),))]
    )
    engine.start()
    try:
        assert entered.wait(2)
        engine.cancel_phase("class", "prepare")
        contexts[0].progress_reporter({"completed": 100})
        engine.report_phase_progress("class", "prepare", "download", {"completed": 100})
    finally:
        engine.stop()
    assert [update.progress.completed for update in updates] == [1]
    saved = json.loads((tmp_path / "scheduler_state.json").read_text())["phases"][0]
    assert saved["state"] == "completed"
    assert saved["meta"]["cancelled"] is True
    assert "progress" not in saved["meta"]
    assert saved["groups"][0]["steps"][0]["meta"]["progress"]["completed"] == 1


@user_context("u-alice")
def test_cancelled_initialization_rejects_late_progress_and_stage(tmp_path):
    entered = threading.Event()
    updates = []

    def prepare(record, ctx):
        ctx.set_stage("probe")
        ctx.report_progress(1, 2, "sources")
        entered.set()
        assert ctx.cancel_event.wait(2)
        ctx.report_progress(2, 2, "sources")
        ctx.set_stage("late")

    engine = SchedulerEngine(tmp_path, on_progress=updates.append)
    engine.register_phase_factory("prepare", lambda record: (), prepare=prepare)
    engine.create_phase("class", "prepare")
    engine.start()
    try:
        assert entered.wait(2)
        engine.cancel_phase("class", "prepare")
    finally:
        engine.stop()
    assert [update.progress.completed for update in updates] == [1]
    saved = json.loads((tmp_path / "scheduler_state.json").read_text())["phases"][0]
    assert saved["state"] == "completed"
    assert saved["meta"]["cancelled"] is True
    initialization = saved["meta"]["initialization"]
    assert initialization["stage"] == "probe"
    assert initialization["progress"]["completed"] == 1
