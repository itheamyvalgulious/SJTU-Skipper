from __future__ import annotations

import json
import threading
from contextlib import contextmanager

import pytest

from config import AppConfig
from core.context import get_current_user_id, user_context
from core.events import EventBus
from core.plugin import Plugin, PluginError
from core.runtime import build_runtime
from core.scheduler import (
    FileSpec,
    PhaseWorkspace,
    SchedulerEngine,
    StepGroupSpec,
    StepSpec,
    StepWorkspace,
    TaskState,
)


@user_context("u-alice")
def test_repeat_start_preserves_active_group(tmp_path):
    entered, release, finished = (threading.Event() for _ in range(3))
    runs = []

    def run(ctx):
        runs.append(ctx.user_id)
        ctx.workspace.path("draft").write_bytes(b"1")
        entered.set()
        release.wait(2)

    def observe(snapshot):
        if snapshot.phases and snapshot.phases[0].state == TaskState.COMPLETED:
            finished.set()

    engine = SchedulerEngine(tmp_path, on_state_change=observe)
    engine.register_pool("owner", "io", "IO", default_limit=1)
    step = StepSpec("write", run, quota_fn=lambda ctx: {"io": 1})
    engine.create_phase("c", "p", (StepGroupSpec("g", (step,)),))
    engine.start()
    try:
        assert entered.wait(2)
        engine.start()
        assert engine.read_draft("c", "p", "write", "draft") == b"1"
        engine.unregister_pools("owner")
        engine.register_pool("owner", "io", "IO", default_limit=1)
        assert engine.list_pools()[0]["used"] == 1
        release.set()
        assert finished.wait(2)
        assert runs == ["u-alice"]
        assert engine.list_pools()[0]["used"] == 0
    finally:
        release.set()
        engine.stop()


@user_context("u-alice")
def test_stop_during_publication_retries_group(tmp_path):
    publishing = threading.Event()
    completed = threading.Event()
    runs = []

    @contextmanager
    def output(ctx):
        yield object()
        publishing.set()
        ctx.resources.cancel_event.wait(2)

    def run(ctx):
        runs.append(ctx.step_id)
        if len(runs) == 1:
            ctx.resources.acquire("output", lambda: output(ctx))
        else:
            completed.set()

    engine = SchedulerEngine(tmp_path)
    engine.create_phase("c", "p", (StepGroupSpec("g", (StepSpec("s", run),)),))
    engine.start()
    try:
        assert publishing.wait(2)
    finally:
        engine.stop()
    assert engine.snapshot().phases[0].state == TaskState.PENDING
    engine.start()
    try:
        assert completed.wait(2)
        assert runs == ["s", "s"]
    finally:
        engine.stop()


@user_context("u-alice")
def test_recovery_distinguishes_empty_and_uninitialized_phases(tmp_path):
    engine = SchedulerEngine(tmp_path)
    engine.create_phase("c", "empty", ())
    engine.create_phase("c", "deferred")
    completed = threading.Event()

    def observe(snapshot):
        if all(phase.state == TaskState.COMPLETED for phase in snapshot.phases):
            completed.set()

    calls = []

    def factory(record):
        calls.append(record.phase)
        return ()

    recovered = SchedulerEngine(tmp_path, on_state_change=observe)
    recovered.register_phase_factory("deferred", factory)
    recovered.start()
    try:
        assert completed.wait(2)
        assert calls == ["deferred"]
        assert not any(p.meta.get("cancelled") for p in recovered.snapshot().phases)
    finally:
        recovered.stop()


@user_context("u-alice")
def test_recovery_finishes_interrupted_cancellation(tmp_path):
    engine = SchedulerEngine(tmp_path)
    step = StepSpec("work", lambda ctx: None)
    engine.create_phase("c", "p", (StepGroupSpec("g", (step,)),))
    state_path = tmp_path / "scheduler_state.json"
    state = json.loads(state_path.read_bytes())
    phase = state["phases"][0]
    phase["meta"]["cancelled"] = True
    phase["state"] = phase["groups"][0]["state"] = "running"
    state["phase_order"] = {}
    state_path.write_text(json.dumps(state))
    recovered = SchedulerEngine(tmp_path)
    recovered.start()
    try:
        snapshot = recovered.snapshot()
        assert not snapshot.phase_order
        assert snapshot.phases[0].state == TaskState.COMPLETED
        assert snapshot.phases[0].groups == []
        assert snapshot.phases[0].meta["cancelled"] is True
        recovered.clear_phase_output("c", "p")
        assert not recovered.snapshot().phases
    finally:
        recovered.stop()


@user_context("u-alice")
def test_initialization_allows_concurrent_snapshot(tmp_path):
    entered, release, ran, observed = (threading.Event() for _ in range(4))
    engine = SchedulerEngine(tmp_path)

    def initialized(record):
        entered.set()
        release.wait(3)

    def inspect():
        snapshot = engine.user_snapshot("u-alice")
        if snapshot.phases[0].groups[0].state == TaskState.PENDING:
            observed.set()

    step = StepSpec("s", lambda ctx: ran.set())
    engine.register_phase_factory(
        "p", lambda record: (StepGroupSpec("g", (step,)),), on_initialized=initialized
    )
    engine.create_phase("c", "p")
    engine.start()
    try:
        assert entered.wait(2)
        reader = threading.Thread(target=inspect)
        reader.start()
        assert observed.wait(2)
        reader.join()
        assert not ran.is_set()
        release.set()
        assert ran.wait(2)
    finally:
        release.set()
        engine.stop()


@user_context("u-alice")
def test_factory_cannot_run_a_different_step_on_recovery(tmp_path):
    engine = SchedulerEngine(tmp_path)
    step = StepSpec("original", lambda ctx: None)
    engine.create_phase("c", "p", (StepGroupSpec("g", (step,)),))
    ran, failed = threading.Event(), threading.Event()
    replacement = StepSpec("other", lambda ctx: ran.set())
    recovered = SchedulerEngine(tmp_path, on_error=lambda message, uid: failed.set())
    recovered.register_phase_factory(
        "p", lambda record: (StepGroupSpec("g", (replacement,)),)
    )
    recovered.start()
    try:
        assert failed.wait(2)
        assert not ran.is_set()
        assert recovered.snapshot().phases[0].meta["failed"]
    finally:
        recovered.stop()


@user_context("u-alice")
def test_workspace_rejects_links_and_invalid_components(tmp_path):
    with pytest.raises(ValueError):
        FileSpec(phase="../other", path="file")
    with pytest.raises(ValueError):
        StepWorkspace(tmp_path, "c", "p", "../step")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "file"
    target.write_bytes(b"1")
    with StepWorkspace(tmp_path, "c", "p", "step") as workspace:
        workspace.path("link").symlink_to(outside, target_is_directory=True)
        with pytest.raises(ValueError):
            workspace.read_draft("link/file")
        workspace.path("output").mkdir()
        workspace.path("output/file").write_bytes(b"2")
        phase = PhaseWorkspace(tmp_path, "c", "p")
        phase.workspace_dir.mkdir(parents=True)
        phase.resolve("output").symlink_to(outside, target_is_directory=True)
        with pytest.raises(ValueError):
            workspace.commit(("output",))
        phase.clear()
    assert target.read_bytes() == b"1"


def test_stop_timeout_keeps_one_dispatcher():
    bus = EventBus()
    entered, release = threading.Event(), threading.Event()
    seen = []

    def first(event):
        entered.set()
        release.wait(2)
        seen.append((event.type, get_current_user_id()))

    bus.once("first", first)
    bus.on("next", lambda event: seen.append((event.type, get_current_user_id())))
    bus.start()
    try:
        bus.emit("first", user_id="u-alice")
        assert entered.wait(2)
        bus.stop(timeout=0)
        bus.start()
        bus.emit("next", user_id="../invalid")
        bus.emit("next", user_id="u-bob")
        release.set()
        assert bus.flush(2)
        assert seen == [("first", "u-alice"), ("next", "u-bob")]
    finally:
        release.set()
        bus.stop()


def test_reload_keeps_origins_and_transitive_dependents(tmp_path):
    source = tmp_path / "provider.py"
    body = """from core.plugin import Plugin
class Provider(Plugin):
    id = "provider"
    provides = ("value",)
    def setup(self, ctx):
        ctx.register_service("value", 1)
"""
    source.write_text(body)
    values = []

    class Middle(Plugin):
        id = "middle"
        requires = ("provider",)

        def setup(self, ctx):
            ctx.register_service("forward", ctx.require("value"))

    class Consumer(Plugin):
        id = "consumer"
        requires = ("middle",)

        def setup(self, ctx):
            values.append(ctx.require("forward"))

    runtime = build_runtime(AppConfig(data_dir=tmp_path))
    runtime.start()
    try:
        runtime.load_plugin(str(source))
        runtime.load_plugin(Middle)
        runtime.load_plugin(Consumer)
        source.write_text(body.replace(", 1)", ", 2)"))
        runtime.reload_plugin("provider")
        runtime.reload_plugin("provider")
        assert values == [1, 2, 2]
        assert runtime.plugins.loaded == ["provider", "middle", "consumer"]
    finally:
        runtime.stop()


def test_failed_setup_restores_injected_service(tmp_path):
    class Broken(Plugin):
        id = "provider"
        provides = ("llm", "missing")

        def setup(self, ctx):
            ctx.register_service("llm", object())
            ctx.events.on("demo", lambda event: None)

    original = object()
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path), plugins=[Broken], llm=original
    )
    try:
        with pytest.raises(PluginError):
            runtime.start()
        assert runtime.services.get("llm") is original
        assert runtime.bus.handler_count("demo") == 0
        assert not runtime.plugins.loaded
    finally:
        runtime.stop()
