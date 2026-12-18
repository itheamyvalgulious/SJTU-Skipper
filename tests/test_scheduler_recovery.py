from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from core.context import user_context
from core.scheduler import (
    FileSpec,
    PhaseDep,
    PhaseKey,
    PhaseWorkspace,
    SchedulerEngine,
    Scope,
    StepGroupSpec,
    StepSpec,
    StepWorkspace,
    TaskState,
)


def _dependency(phase: str) -> PhaseDep:
    return PhaseDep(
        key=PhaseKey(user_id="u-alice", scope=Scope(id="class"), phase=phase)
    )


@user_context("u-alice")
def test_pool_registration_preserves_saved_work_and_factory_recovers_it(tmp_path: Path):
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "llm", "LLM", default_limit=1)
    group = StepGroupSpec("write", (StepSpec("write", lambda ctx: None),))
    engine.create_phase("class", "note", (group,), meta={"instruction": "revise"})
    state_path = tmp_path / "scheduler_state.json"
    state = json.loads(state_path.read_text())
    phase = state["phases"][0]
    phase["state"] = phase["groups"][0]["state"] = phase["groups"][0]["steps"][0][
        "state"
    ] = "running"
    state["pools"][0]["used"] = 1
    state_path.write_text(json.dumps(state))
    completed = threading.Event()

    def restore(record):
        assert record.meta["instruction"] == "revise"

        def write(ctx):
            ctx.workspace.path("note_main.md").write_text("Recovered")

        return (
            StepGroupSpec(
                "write",
                (
                    StepSpec(
                        "write",
                        write,
                        writes=("note_main.md",),
                        quota_fn=lambda ctx: {"llm": 1},
                    ),
                ),
            ),
        )

    recovered = SchedulerEngine(
        tmp_path,
        on_state_change=lambda state: (
            completed.set()
            if state.phases and state.phases[0].state == TaskState.COMPLETED
            else None
        ),
    )
    recovered.register_pool("test", "llm", "LLM", default_limit=1)
    recovered.register_phase_factory("note", restore)
    recovered.start()
    try:
        assert completed.wait(2)
    finally:
        recovered.stop()
    assert (
        PhaseWorkspace(tmp_path, "class", "note").resolve("note_main.md").read_text()
        == "Recovered"
    )
    assert recovered.list_pools()[0]["used"] == 0


@user_context("u-alice")
def test_group_failure_stops_consumers_without_retry_and_can_rerun(tmp_path: Path):
    failed = threading.Event()
    consumer_stopped = threading.Event()
    persisted = threading.Event()

    def fail(ctx):
        failed.set()
        raise RuntimeError("Provider rejected request")

    def consume(ctx):
        ctx.channel.channel("audio").get(ctx.cancel_event)
        consumer_stopped.set()

    engine = SchedulerEngine(
        tmp_path,
        on_state_change=lambda state: (
            persisted.set()
            if state.phases
            and (
                state.phases[0].meta.get("error")
                or any(
                    step.error
                    for phase in state.phases
                    for group in phase.groups
                    for step in group.steps
                )
            )
            else None
        ),
    )
    engine.start()
    try:
        engine.create_phase(
            "class",
            "prepare",
            (
                StepGroupSpec(
                    "live", (StepSpec("producer", fail), StepSpec("consumer", consume))
                ),
            ),
        )
        assert failed.wait(2)
        assert consumer_stopped.wait(2)
        assert persisted.wait(2)
    finally:
        engine.stop()
    phase = engine.snapshot().phases[0]
    assert phase.state == TaskState.COMPLETED
    assert phase.meta["cancelled"] is True
    assert phase.meta["error"] is not None
    assert "Provider rejected request" in phase.meta["error"]
    assert phase.groups == []
    engine.create_phase(
        "class",
        "prepare",
        (StepGroupSpec("retry", (StepSpec("retry", lambda ctx: None),)),),
        replace_completed=True,
    )


@pytest.mark.parametrize("terminal", ["failure", "cancel"])
@user_context("u-alice")
def test_terminal_phase_can_clear_while_other_class_runs(tmp_path, terminal):
    other_started, release, reported = (threading.Event() for _ in range(3))
    errors = []
    engine = SchedulerEngine(
        tmp_path, on_error=lambda error, uid: (errors.append(error), reported.set())
    )

    def hold(ctx):
        other_started.set()
        assert release.wait(2)

    def run(ctx):
        if terminal == "cancel":
            assert ctx.cancel_event.wait(2)
        else:
            raise ValueError("provider")

    engine.create_phase(
        "other", "work", (StepGroupSpec("hold", (StepSpec("hold", hold),)),)
    )
    engine.create_phase(
        "class",
        "derived",
        (
            StepGroupSpec(
                "wait", (StepSpec("wait", lambda ctx: pytest.fail("cancelled")),)
            ),
        ),
        depends_on=(_dependency("source"),),
    )
    output = PhaseWorkspace(tmp_path, "class", "source").resolve("saved.txt")
    output.parent.mkdir(parents=True)
    output.write_text("saved")
    engine.start()
    try:
        assert other_started.wait(2)
        engine.create_phase(
            "class", "source", (StepGroupSpec("work", (StepSpec("work", run),)),)
        )
        if terminal == "failure":
            assert reported.wait(2)
            assert len(errors) == 1
        else:
            engine.cancel_phase("class", "source")
        phases = {
            phase.class_id + "/" + phase.phase: phase
            for phase in engine.snapshot().phases
        }
        assert phases["other/work"].state == TaskState.RUNNING
        assert phases["class/source"].state == TaskState.COMPLETED
        assert phases["class/source"].meta["cancelled"] is True
        assert phases["class/derived"].state == TaskState.COMPLETED
        assert phases["class/derived"].meta["cancelled"] is True
        engine.cancel_phase("class", "source", error="duplicate")
        assert len(errors) == (1 if terminal == "failure" else 0)
        engine.clear_phase_output("class", "source")
        assert not output.exists()
        assert [phase.class_id for phase in engine.snapshot().phases] == ["other"]
    finally:
        release.set()
        engine.stop()


@user_context("u-alice")
def test_cancel_cleans_every_step_and_draft_lookup_uses_exact_step(tmp_path: Path):
    ready = [threading.Event(), threading.Event()]

    def run(index, ctx):
        ctx.workspace.path("draft.md").write_text(str(index))
        ready[index].set()
        ctx.cancel_event.wait()

    engine = SchedulerEngine(tmp_path)
    engine.start()
    try:
        engine.create_phase(
            "class",
            "note",
            (
                StepGroupSpec(
                    "writers",
                    tuple(
                        StepSpec(
                            f"writer-{index}", lambda ctx, index=index: run(index, ctx)
                        )
                        for index in range(2)
                    ),
                ),
            ),
        )
        assert all(event.wait(2) for event in ready)
        assert engine.read_draft("class", "note", "writer-1", "draft.md") == b"1"
        assert engine.read_draft("class", "note", "missing", "draft.md") is None
        engine.cancel_phase("class", "note")
        assert not list((tmp_path / "tmp").rglob("draft.md"))
        assert engine.snapshot().phase_order == []
    finally:
        engine.stop()


@user_context("u-alice")
def test_clear_traverses_only_declared_dependencies(tmp_path: Path):
    engine = SchedulerEngine(tmp_path)
    dependencies = {
        "origin": (),
        "derived": (_dependency("origin"),),
        "view": (_dependency("derived"),),
        "ask": (),
    }
    for phase, depends_on in dependencies.items():
        target = PhaseWorkspace(tmp_path, "class", phase).resolve("saved.txt")
        target.parent.mkdir(parents=True)
        target.write_text(phase)
        engine.create_phase("class", phase, (), depends_on=depends_on)
        engine.cancel_phase("class", phase)
    engine.clear_phase_output("class", "origin")
    assert [phase.phase for phase in engine.snapshot().phases] == ["ask"]
    for phase in ("origin", "derived", "view"):
        assert (
            not PhaseWorkspace(tmp_path, "class", phase).resolve("saved.txt").exists()
        )
    assert (
        PhaseWorkspace(tmp_path, "class", "ask").resolve("saved.txt").read_text()
        == "ask"
    )
    engine.create_phase("class", "origin", ())


@user_context("u-alice")
def test_replace_rejects_active_transitive_dependents(tmp_path: Path):
    engine = SchedulerEngine(tmp_path)
    engine.create_phase("class", "origin", ())
    engine.cancel_phase("class", "origin")
    engine.create_phase("class", "derived", (), depends_on=(_dependency("origin"),))
    engine.cancel_phase("class", "derived")
    group = StepGroupSpec("work", (StepSpec("work", lambda ctx: None),))
    engine.create_phase("class", "view", (group,), depends_on=(_dependency("derived"),))
    with pytest.raises(RuntimeError):
        engine.create_phase("class", "origin", (), replace_completed=True)
    engine.create_phase("class", "unrelated", ())
    engine.create_phase("other", "origin", ())
    engine.cancel_phase("other", "origin")
    engine.create_phase("other", "origin", (), replace_completed=True)


@user_context("u-alice")
def test_clear_rejects_active_downstream_without_deleting_output(tmp_path: Path):
    engine = SchedulerEngine(tmp_path)
    target = PhaseWorkspace(tmp_path, "class", "origin").resolve("saved.txt")
    target.parent.mkdir(parents=True)
    target.write_text("preserved")
    engine.create_phase("class", "origin", ())
    engine.cancel_phase("class", "origin")
    group = StepGroupSpec("work", (StepSpec("work", lambda ctx: None),))
    engine.create_phase(
        "class", "derived", (group,), depends_on=(_dependency("origin"),)
    )
    with pytest.raises(RuntimeError):
        engine.clear_phase_output("class", "origin")
    assert target.read_text() == "preserved"


@user_context("u-alice")
def test_dynamic_quota_reads_staged_inputs_once(tmp_path: Path):
    target = PhaseWorkspace(tmp_path, "class", "prepare").resolve("quota.txt")
    target.parent.mkdir(parents=True)
    target.write_text("1")
    calls = []
    ran = threading.Event()

    def quota(ctx):
        calls.append(ctx.workspace.path("quota.txt").read_text())
        return {"llm": int(calls[-1])}

    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "llm", "LLM", default_limit=1)
    engine.start()
    try:
        engine.create_phase(
            "class",
            "prepare",
            (
                StepGroupSpec(
                    "run",
                    (
                        StepSpec(
                            "run",
                            lambda ctx: ran.set(),
                            reads=(FileSpec(phase="prepare", path="quota.txt"),),
                            quota_fn=quota,
                        ),
                    ),
                ),
            ),
        )
        assert ran.wait(2)
    finally:
        engine.stop()
    assert calls == ["1"]


@user_context("u-alice")
def test_cancel_prepare_completes_pending_downstream_without_running_it(tmp_path: Path):
    engine = SchedulerEngine(tmp_path)
    started = threading.Event()
    ran_note = threading.Event()

    def prepare(ctx):
        started.set()
        ctx.cancel_event.wait()

    engine.start()
    try:
        engine.create_phase(
            "class",
            "prepare",
            (StepGroupSpec("prepare", (StepSpec("prepare", prepare),)),),
        )
        engine.create_phase(
            "class",
            "note",
            (StepGroupSpec("write", (StepSpec("write", lambda ctx: ran_note.set()),)),),
            depends_on=(_dependency("prepare"),),
        )
        assert started.wait(2)
        engine.cancel_phase("class", "prepare")
        note = next(
            phase for phase in engine.snapshot().phases if phase.phase == "note"
        )
        assert note.state == TaskState.COMPLETED
        assert note.meta["cancelled"] is True
        assert not ran_note.is_set()
        assert engine.snapshot().phase_order == []
    finally:
        engine.stop()


def test_channel_created_after_group_close_is_already_closed():
    from core.scheduler import EOF, GroupChannel

    channels = GroupChannel()
    channels.close_all()
    channel = channels.channel("late-consumer")
    assert channel.get() is EOF
    assert channel.put("must-not-publish") is False


@user_context("u-alice")
def test_rejected_quota_does_not_clone_and_admission_isolates_inputs(
    tmp_path: Path, monkeypatch
):
    source = PhaseWorkspace(tmp_path, "class", "prepare").resolve("media")
    source.parent.mkdir(parents=True)
    source.write_bytes(b"original")
    clones = []
    clone_file = StepWorkspace._clone_file

    def clone(src, dst):
        clones.append((src, dst))
        clone_file(src, dst)

    monkeypatch.setattr(StepWorkspace, "_clone_file", staticmethod(clone))
    ran = threading.Event()
    observed = []

    def quota(ctx):
        observed.append(ctx.workspace.path("media"))
        assert observed[-1].read_bytes() == b"original"
        return {"io": 2}

    def run(ctx):
        isolated = ctx.workspace.path("media")
        assert isolated != source
        isolated.write_bytes(b"edited")
        ran.set()

    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "io", "IO", default_limit=2)
    gate = threading.Event()
    engine.create_phase(
        "busy",
        "prepare",
        (
            StepGroupSpec(
                "hold",
                (
                    StepSpec(
                        "hold",
                        lambda ctx: gate.wait(2),
                        quota_fn=lambda ctx: {"io": 1},
                    ),
                ),
            ),
        ),
    )
    engine.start()
    try:
        engine.create_phase(
            "class",
            "prepare",
            (
                StepGroupSpec(
                    "read",
                    (
                        StepSpec(
                            "read",
                            run,
                            reads=(FileSpec(phase="prepare", path="media"),),
                            quota_fn=quota,
                        ),
                    ),
                ),
            ),
        )
        engine.set_pool_limit("io", 1)
        assert observed == [source, source]
        assert clones == []
        assert not list((tmp_path / "tmp").rglob("media"))
        gate.set()
        engine.set_pool_limit("io", 2)
        assert ran.wait(2)
    finally:
        engine.stop()
    assert len(clones) == 1
    assert source.read_bytes() == b"original"


@user_context("u-alice")
def test_preparation_failure_cleans_group_and_schedules_other_groups(
    tmp_path: Path, monkeypatch
):
    source = PhaseWorkspace(tmp_path, "class", "prepare").resolve("media")
    source.parent.mkdir(parents=True)
    source.write_bytes(b"input")
    clone_file = StepWorkspace._clone_file

    def clone(src, dst):
        clone_file(src, dst)
        if "broken-" in str(dst):
            raise OSError("cannot prepare input")

    monkeypatch.setattr(StepWorkspace, "_clone_file", staticmethod(clone))
    ran = threading.Event()
    completed = threading.Event()

    def state_changed(snapshot):
        if snapshot.phases and snapshot.phases[0].meta.get("cancelled"):
            completed.set()

    engine = SchedulerEngine(tmp_path, on_state_change=state_changed)
    engine.start()
    try:
        engine.create_phase(
            "class",
            "prepare",
            (
                StepGroupSpec(
                    "broken",
                    (
                        StepSpec(
                            "broken",
                            lambda ctx: None,
                            reads=(FileSpec(phase="prepare", path="media"),),
                        ),
                    ),
                ),
                StepGroupSpec("healthy", (StepSpec("healthy", lambda ctx: ran.set()),)),
            ),
        )
        assert ran.wait(2)
        assert completed.wait(2)
    finally:
        engine.stop()
    phase = engine.snapshot().phases[0]
    assert phase.meta["error"] is not None
    assert phase.meta["failed"] is True
    assert phase.meta["cancelled"] is True
    assert phase.groups == []
    assert not list((tmp_path / "tmp").rglob("media"))


@user_context("u-alice")
def test_initialization_installs_full_dag_before_execution(tmp_path):
    entered, release, completed = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    snapshots, callbacks, ran, observed_progress = [], [], [], []
    engine = SchedulerEngine(
        tmp_path,
        on_state_change=lambda state: (
            snapshots.append(state),
            completed.set()
            if state.phases and state.phases[0].state == TaskState.COMPLETED
            else None,
        ),
    )

    def prepare(record, ctx):
        ctx.set_stage("resolve")
        entered.set()
        assert release.wait(2)
        record.meta["resolved"] = True

    def factory(record):
        assert record.meta["resolved"] is True

        def run(ctx):
            phase = engine.snapshot().phases[0]
            assert [group.id for group in phase.groups] == ["one", "two"]
            assert callbacks == ["class"]
            ran.append(ctx.step_id)
            ctx.report_progress(1, 1, "seconds")
            if ctx.step_id == "two":
                observed_progress.append(
                    engine.snapshot().phases[0].groups[1].steps[0].meta["progress"]
                )

        return (
            StepGroupSpec("one", (StepSpec("one", run),)),
            StepGroupSpec("two", (StepSpec("two", run),), depends_on=("one",)),
        )

    def initialized(record):
        callbacks.append(record.class_id)

    engine.register_phase_factory(
        "generic", factory, prepare=prepare, on_initialized=initialized
    )
    engine.start()
    try:
        engine.create_phase("class", "generic")
        assert entered.wait(1)
        assert snapshots[0].phases == []
        admitted = next(state.phases[0] for state in snapshots if state.phases)
        assert admitted.meta["initialization"]["state"] == TaskState.PENDING
        assert engine.snapshot().phases[0].groups == []
        with pytest.raises(RuntimeError):
            engine.create_phase("class", "generic", replace_completed=True)
        release.set()
        assert completed.wait(2)
        assert ran == ["one", "two"]
        assert observed_progress == [
            {
                "completed": 1,
                "total": 1,
                "unit": "seconds",
            }
        ]
        assert engine.snapshot().phases[0].groups == []
    finally:
        release.set()
        engine.stop()


@pytest.mark.parametrize("failure", ["prepare", "factory", "callback"])
@user_context("u-alice")
def test_initialization_failure_notifies_once_and_can_retry(tmp_path, failure):
    errors, ran = [], []
    failed, completed = threading.Event(), threading.Event()
    engine = SchedulerEngine(
        tmp_path, on_error=lambda message, uid: (errors.append(message), failed.set())
    )
    attempt = [0]

    def prepare(record, ctx):
        if attempt[0] == 0 and failure == "prepare":
            raise ValueError("fixture")

    def factory(record):
        if attempt[0] == 0 and failure == "factory":
            raise ValueError("fixture")
        return (
            StepGroupSpec(
                "work",
                (StepSpec("work", lambda ctx: (ran.append(1), completed.set())),),
            ),
        )

    def initialized(record):
        if attempt[0] == 0 and failure == "callback":
            raise ValueError("fixture")

    engine.register_phase_factory(
        "generic", factory, prepare=prepare, on_initialized=initialized
    )
    engine.start()
    try:
        engine.create_phase("class", "generic")
        assert failed.wait(2)
        phase = engine.snapshot().phases[0]
        assert phase.state == TaskState.COMPLETED
        assert phase.meta["cancelled"] is True
        assert phase.meta["initialization"]["error"] is not None
        assert ran == []
        engine.reorder_phases([])
        assert len(errors) == 1
        attempt[0] += 1
        engine.create_phase("class", "generic", replace_completed=True)
        assert completed.wait(2)
        assert ran == [1]
    finally:
        engine.stop()


@user_context("u-alice")
def test_initialization_restart_reuses_registered_factory(tmp_path):
    entered, completed = threading.Event(), threading.Event()
    callbacks, preparations = [], []

    def prepare(record, ctx):
        preparations.append(record.class_id)
        if len(preparations) == 1:
            entered.set()
            ctx.cancel_event.wait(2)
        record.meta["resolved"] = True

    def factory(record):
        assert record.meta["resolved"] is True
        return (
            StepGroupSpec("work", (StepSpec("work", lambda ctx: completed.set()),)),
        )

    def initialized(record):
        callbacks.append(record.class_id)

    engine = SchedulerEngine(tmp_path)
    engine.register_phase_factory(
        "generic", factory, prepare=prepare, on_initialized=initialized
    )
    engine.start()
    engine.create_phase("class", "generic")
    assert entered.wait(2)
    engine.stop()
    assert engine.snapshot().phases[0].state == TaskState.PENDING
    recovered = SchedulerEngine(tmp_path)
    recovered.register_phase_factory(
        "generic", factory, prepare=prepare, on_initialized=initialized
    )
    recovered.start()
    try:
        assert completed.wait(2)
        assert preparations == ["class", "class"]
        assert callbacks == ["class"]
    finally:
        recovered.stop()


@user_context("u-alice")
def test_materialized_restart_does_not_repeat_initialization(tmp_path):
    entered, complete = threading.Event(), threading.Event()
    calls = []

    def factory(record):
        def run(ctx):
            calls.append("run")
            if len(calls) == 2:
                entered.set()
                ctx.cancel_event.wait(2)
            else:
                complete.set()

        return (StepGroupSpec("work", (StepSpec("work", run),)),)

    def prepare(record, ctx):
        calls.append("prepare")

    engine = SchedulerEngine(tmp_path)
    engine.register_phase_factory("generic", factory, prepare=prepare)
    engine.start()
    engine.create_phase("class", "generic")
    assert entered.wait(2)
    engine.stop()
    assert (
        engine.snapshot().phases[0].meta["initialization"]["state"]
        == TaskState.COMPLETED
    )
    recovered = SchedulerEngine(tmp_path)
    recovered.register_phase_factory(
        "generic",
        factory,
        prepare=prepare,
        on_initialized=lambda record: pytest.fail("Repeated initialization"),
    )
    recovered.start()
    try:
        assert complete.wait(2)
        assert calls == ["prepare", "run", "run"]
    finally:
        recovered.stop()


@user_context("u-alice")
def test_process_failure_preserves_stderr(tmp_path):
    import subprocess
    import sys

    from core.scheduler.models import (
        CancellationEvent,
        PreparationContext,
        ProcessError,
    )

    ctx = PreparationContext(
        "u-alice", Scope(id="class"), "prepare", CancellationEvent()
    )
    with pytest.raises(ProcessError) as failure:
        ctx.run_process(
            [
                sys.executable,
                "-c",
                "import sys; sys.stderr.buffer.write(bytes([65, 66, 67])); sys.exit(73)",
            ]
        )
    assert isinstance(failure.value, subprocess.CalledProcessError)
    assert failure.value.returncode == 73
    assert failure.value.stderr == b"ABC"


@pytest.mark.parametrize("self_cancel", [False, True])
@user_context("u-alice")
def test_failure_does_not_record_killed_peer_as_second_error(tmp_path, self_cancel):
    entered, finished = threading.Event(), threading.Event()

    def peer(ctx):
        entered.set()
        assert ctx.cancel_event.wait(2)
        from core.scheduler.models import ProcessError

        raise ProcessError(-9, ["ffmpeg"], b"", b"")

    def fail(ctx):
        assert entered.wait(2)
        if self_cancel:
            ctx.cancel_event.set()
        raise OSError(73, "source")

    engine = SchedulerEngine(
        tmp_path,
        on_state_change=lambda state: (
            finished.set()
            if state.phases and state.phases[0].state == TaskState.COMPLETED
            else None
        ),
    )
    engine.create_phase(
        "class",
        "prepare",
        [
            StepGroupSpec("peer", (StepSpec("peer", peer),)),
            StepGroupSpec("source", (StepSpec("source", fail),)),
        ],
    )
    engine.start()
    try:
        assert finished.wait(2)
    finally:
        engine.stop()
    phase = engine.snapshot().phases[0]
    assert phase.groups == []
    assert "source" in phase.meta["error"]
    assert "ffmpeg" not in phase.meta["error"]


@user_context("u-alice")
def test_completed_prepare_phase_compacts_groups_and_preserves_prepared_flag(tmp_path):
    done = threading.Event()
    engine = SchedulerEngine(
        tmp_path,
        on_state_change=lambda state: (
            done.set()
            if state.phases and state.phases[0].state == TaskState.COMPLETED
            else None
        ),
    )
    engine.create_phase(
        "class",
        "prepare",
        (
            StepGroupSpec(
                "g1",
                (
                    StepSpec("stt_run", lambda ctx: None),
                    StepSpec("video_dl", lambda ctx: None),
                ),
            ),
        ),
    )
    engine.start()
    try:
        assert done.wait(2)
    finally:
        engine.stop()

    phase = engine.snapshot().phases[0]
    assert phase.state == TaskState.COMPLETED
    assert phase.groups == []
    assert phase.meta["prepared"] is True


@user_context("u-alice")
def test_startup_compacts_legacy_completed_phases_on_disk(tmp_path):
    state_path = tmp_path / "scheduler_state.json"
    state_path.write_text(
        json.dumps(
            {
                "phases": [
                    {
                        "user_id": "u-alice",
                        "class_id": "c-legacy",
                        "phase": "prepare",
                        "state": "completed",
                        "scope": {"kind": "class", "id": "c-legacy"},
                        "groups": [
                            {
                                "id": "g1",
                                "state": "completed",
                                "steps": [
                                    {"id": "stt_run", "state": "completed", "meta": {}},
                                    {
                                        "id": "ocr_skip",
                                        "state": "completed",
                                        "error": "boom",
                                        "meta": {},
                                    },
                                ],
                            }
                        ],
                        "meta": {},
                    }
                ],
                "phase_order": {},
            }
        )
    )
    recovered = SchedulerEngine(tmp_path)
    phase = recovered.snapshot().phases[0]
    assert phase.groups == []
    assert phase.meta["prepared"] is False
    assert phase.meta["error"] == "boom"
    persisted = json.loads(state_path.read_text())["phases"][0]
    assert persisted["groups"] == []
    assert persisted["meta"]["prepared"] is False
    assert persisted["meta"]["error"] == "boom"
