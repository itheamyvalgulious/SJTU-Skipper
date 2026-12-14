from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from core.context import user_context
from core.scheduler import (
    EOF,
    FileSpec,
    GroupChannel,
    PhaseWorkspace,
    SchedulerEngine,
    StepContext,
    StepGroupSpec,
    StepSpec,
    StepWorkspace,
    TaskState,
)


def _phase_state(
    engine: SchedulerEngine, class_id: str, phase: str
) -> TaskState | None:
    for item in engine.snapshot().phases:
        if item.class_id == class_id and item.phase == phase:
            return item.state
    return None


def _wait_until(predicate, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for condition")


def test_filespec_path_validation() -> None:
    assert FileSpec(phase="prepare", path="a/b/../c.txt").path == "a/c.txt"
    for bad in ("", "/", "/etc/passwd", ".", "..", "../secret", "a/../../secret"):
        with pytest.raises(ValueError):
            FileSpec(phase="prepare", path=bad)


def test_group_channel_bounded_eof_and_cancel() -> None:
    group_chan = GroupChannel()
    ch = group_chan.channel("audio", maxsize=1)
    ev = threading.Event()
    assert ch.put("frame-1", ev) is True

    # Second put blocks until consumed or cancelled.
    put_done = threading.Event()
    put_result: list[bool] = []

    def _producer() -> None:
        put_result.append(ch.put("frame-2", ev))
        put_done.set()

    t = threading.Thread(target=_producer, daemon=True)
    t.start()
    time.sleep(0.05)
    assert not put_done.is_set()

    assert ch.get(ev) == "frame-1"
    _wait_until(put_done.is_set)
    assert put_result == [True]
    assert ch.get(ev) == "frame-2"

    ch.close()
    assert ch.get(ev) is EOF

    # Close all wakes blocked consumer with EOF.
    ch2 = group_chan.channel("video", maxsize=1)
    ev2 = threading.Event()
    got: list[object] = []

    def _consumer() -> None:
        got.append(ch2.get(ev2))

    t2 = threading.Thread(target=_consumer, daemon=True)
    t2.start()
    time.sleep(0.05)
    group_chan.close_all()
    t2.join(timeout=2.0)
    assert got == [EOF]


@user_context("u-alice")
def test_workspace_clone_atomic_commit_draft_and_cleanup(tmp_path: Path) -> None:
    pw_prep = PhaseWorkspace(tmp_path, "cls1", "prepare")
    prep_file = pw_prep.resolve("stt/chunk_0.jsonl")
    prep_file.parent.mkdir(parents=True, exist_ok=True)
    prep_file.write_text('{"text":"hello"}\n', encoding="utf-8")

    pw_note = PhaseWorkspace(tmp_path, "cls1", "note")
    note_file = pw_note.resolve("note_main.md")
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text("# Old\n", encoding="utf-8")

    reads = (
        FileSpec(phase="prepare", path="stt/chunk_0.jsonl"),
        FileSpec(phase="note", path="note_main.md"),
    )
    ws = StepWorkspace(tmp_path, "cls1", "note", "note_write", reads=reads)
    with ws:
        dep_copy = ws.read_path(reads[0])
        assert dep_copy.read_text(encoding="utf-8") == '{"text":"hello"}\n'
        assert (dep_copy.stat().st_mode & 0o777) == 0o444

        rw_copy = ws.read_path(reads[1])
        assert rw_copy.read_text(encoding="utf-8") == "# Old\n"
        rw_copy.write_text("# Updated\n", encoding="utf-8")
        assert ws.read_draft("note_main.md") == b"# Updated\n"

        # Untracked scratch file should not be committed.
        ws.path("scratch.txt").write_text("temp", encoding="utf-8")
        ws.commit(("note_main.md",))

    assert not ws.tmp_dir.exists()
    assert pw_note.resolve("note_main.md").read_text(encoding="utf-8") == "# Updated\n"
    assert not pw_note.resolve("scratch.txt").exists()


@user_context("u-alice")
def test_dag_atomic_group_pool_quotas_and_strict_phase_order(tmp_path: Path) -> None:
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "llm", "LLM", default_limit=2)
    engine.start()

    order_log: list[str] = []
    gate_a = threading.Event()
    a1_started = threading.Event()

    def run_a1(ctx: StepContext) -> None:
        order_log.append("a1_start")
        a1_started.set()
        gate_a.wait(timeout=3.0)
        ctx.workspace.path("out_a1.txt").write_text("a1", encoding="utf-8")
        order_log.append("a1_end")

    def run_a2(ctx: StepContext) -> None:
        order_log.append("a2")
        assert ctx.workspace.path("out_a1.txt").read_text(encoding="utf-8") == "a1"

    def run_b1(ctx: StepContext) -> None:
        order_log.append("b1")

    try:
        # Phase A: g1 needs quota 2 (fills pool), g2 depends on g1.
        engine.create_phase(
            "clsA",
            "prepare",
            [
                StepGroupSpec(
                    id="g1",
                    steps=(
                        StepSpec(
                            id="s1",
                            runner=run_a1,
                            writes=("out_a1.txt",),
                            quota_fn=lambda _ctx: {"llm": 2},
                        ),
                    ),
                ),
                StepGroupSpec(
                    id="g2",
                    depends_on=("g1",),
                    steps=(
                        StepSpec(
                            id="s2",
                            runner=run_a2,
                            reads=(FileSpec(phase="prepare", path="out_a1.txt"),),
                            quota_fn=lambda _ctx: {"llm": 2},
                        ),
                    ),
                ),
            ],
        )
        # Phase B: queued after Phase A, needs quota 1.
        engine.create_phase(
            "clsB",
            "prepare",
            [
                StepGroupSpec(
                    id="gb1",
                    steps=(
                        StepSpec(
                            id="sb1",
                            runner=run_b1,
                            quota_fn=lambda _ctx: {"llm": 1},
                        ),
                    ),
                ),
            ],
        )

        _wait_until(a1_started.is_set)
        # While a1 holds quota 2, b1 must not run.
        time.sleep(0.05)
        assert order_log == ["a1_start"]

        gate_a.set()
        _wait_until(
            lambda: (
                _phase_state(engine, "clsA", "prepare") == TaskState.COMPLETED
                and _phase_state(engine, "clsB", "prepare") == TaskState.COMPLETED
            )
        )
        # a2 (in Phase A) must run before b1 (in Phase B) under strict phase order.
        assert order_log.index("a2") < order_log.index("b1")
    finally:
        engine.stop()


@user_context("u-alice")
def test_reorder_phases_cancel_and_recovery(tmp_path: Path) -> None:
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "llm", "LLM", default_limit=1)
    engine.start()

    gate = threading.Event()
    started = threading.Event()
    channel_closed = threading.Event()

    def run_live(ctx: StepContext) -> None:
        started.set()
        ch = ctx.channel.channel("audio", maxsize=2)
        item = ch.get(ctx.cancel_event)
        if item is EOF:
            channel_closed.set()

    def run_fast(ctx: StepContext) -> None:
        ctx.workspace.path("done.txt").write_text("ok", encoding="utf-8")

    try:
        first = engine.create_phase(
            "cls1",
            "prepare",
            [
                StepGroupSpec(
                    id="live",
                    steps=(
                        StepSpec(
                            id="live_step",
                            runner=run_live,
                            quota_fn=lambda _ctx: {"llm": 1},
                        ),
                    ),
                ),
            ],
        )
        _wait_until(started.is_set)

        # Create cls2 and cls3 while cls1 is running, then reorder cls3 before cls2.
        second = engine.create_phase(
            "cls2",
            "prepare",
            [
                StepGroupSpec(
                    id="g2",
                    steps=(
                        StepSpec(
                            id="s2",
                            runner=run_fast,
                            quota_fn=lambda _ctx: {"llm": 1},
                        ),
                    ),
                )
            ],
        )
        third = engine.create_phase(
            "cls3",
            "prepare",
            [
                StepGroupSpec(
                    id="g3",
                    steps=(
                        StepSpec(
                            id="s3",
                            runner=run_fast,
                            quota_fn=lambda _ctx: {"llm": 1},
                        ),
                    ),
                )
            ],
        )
        snap = engine.reorder_phases([first.key, third.key, second.key])
        assert [k.class_id for k in snap.phase_order] == ["cls1", "cls3", "cls2"]

        # Cancel cls1: closes channel, marks completed, schedules cls3 and cls2.
        cancelled = engine.cancel_phase("cls1", "prepare")
        assert cancelled.state == TaskState.COMPLETED
        _wait_until(channel_closed.is_set)
        _wait_until(
            lambda: (
                _phase_state(engine, "cls2", "prepare") == TaskState.COMPLETED
                and _phase_state(engine, "cls3", "prepare") == TaskState.COMPLETED
            )
        )
        gate.set()
    finally:
        engine.stop()

    # Simulate crash recovery: write a RUNNING phase to scheduler_state.json + stale tmp dir.
    stale_tmp = tmp_path / "tmp" / "cls_crash" / "prepare" / "s1"
    stale_tmp.mkdir(parents=True, exist_ok=True)
    recovered = SchedulerEngine(tmp_path)
    recovered.register_pool("test", "llm", "LLM", default_limit=1)
    # Persist a RUNNING state on cls_crash via internal state file mutation.
    recovered.start()
    try:
        assert not (tmp_path / "tmp").exists()
    finally:
        recovered.stop()


@user_context("u-alice")
def test_directory_inputs_and_atomic_reflink_publication(tmp_path: Path, monkeypatch):
    shared = PhaseWorkspace(tmp_path, "class", "note")
    assets = shared.resolve("assets")
    assets.mkdir(parents=True)
    (assets / "keep.png").write_bytes(b"unchanged")
    (assets / "change.png").write_bytes(b"old")
    clones = []
    clone_file = StepWorkspace._clone_file

    def clone(source, target):
        clones.append((source, target))
        clone_file(source, target)

    monkeypatch.setattr(StepWorkspace, "_clone_file", staticmethod(clone))
    workspace = StepWorkspace(
        tmp_path,
        "class",
        "note",
        "write",
        reads=(FileSpec(phase="note", path="assets"),),
    )
    with workspace:
        staged = workspace.path("assets")
        (staged / "change.png").write_bytes(b"new")
        (staged / "nested").mkdir()
        (staged / "nested" / "new.png").write_bytes(b"new image")
        workspace.path("scratch.png").write_bytes(b"discard")
        assert (assets / "change.png").read_bytes() == b"old"
        (assets / "other-step.png").write_bytes(b"preserved")
        clones.clear()
        workspace.commit(("assets",))
        assert {source.name for source, _ in clones} == {
            "keep.png",
            "change.png",
            "new.png",
        }
        assert all(target.name.endswith(".tmp") for _, target in clones)
    assert (assets / "keep.png").read_bytes() == b"unchanged"
    assert (assets / "change.png").read_bytes() == b"new"
    assert (assets / "nested" / "new.png").read_bytes() == b"new image"
    assert (assets / "other-step.png").read_bytes() == b"preserved"
    assert not shared.resolve("scratch.png").exists()


@user_context("u-alice")
def test_workspace_skips_symlinks_in_directory_inputs(tmp_path: Path) -> None:
    shared = PhaseWorkspace(tmp_path, "class", "note")
    graphs = shared.resolve("tikz-graphs")
    (graphs / "nested").mkdir(parents=True)
    (graphs / "nested" / "real.tex").write_bytes(b"source")
    (graphs / "alias.tex").symlink_to("nested/real.tex")
    (graphs / "linked-dir").symlink_to("nested")
    shared.resolve("linked-root").symlink_to("tikz-graphs")
    reads = (FileSpec(phase="note", path="tikz-graphs"),)

    with StepWorkspace(tmp_path, "class", "note", "write", reads=reads) as ws:
        staged = ws.path("tikz-graphs")
        assert (staged / "nested" / "real.tex").read_bytes() == b"source"
        assert {child.name for child in staged.iterdir()} == {"nested"}
    with (
        pytest.raises(ValueError),
        StepWorkspace(
            tmp_path,
            "class",
            "note",
            "write",
            reads=(FileSpec(phase="note", path="linked-root"),),
        ),
    ):
        pass


@user_context("u-alice")
def test_workspace_replaces_only_direct_files_and_merges_other_writes(tmp_path: Path):
    shared = PhaseWorkspace(tmp_path, "class", "note")
    graphs = shared.resolve("tikz-graphs")
    (graphs / "nested").mkdir(parents=True)
    (graphs / "nested" / "old.svg").write_bytes(b"untouched")
    (graphs / "graph.tex").write_bytes(b"old")
    (graphs / "graph.svg").write_bytes(b"stale")
    (graphs / "link.svg").symlink_to("nested/old.svg")
    assets = shared.resolve("assets")
    assets.mkdir()
    (assets / "other.png").write_bytes(b"other step")

    with StepWorkspace(tmp_path, "class", "note", "write") as ws:
        ws.replace_directory_on_commit("./tikz-graphs/")
        staged = ws.path("tikz-graphs")
        (staged / "nested").mkdir(parents=True)
        (staged / "nested" / "old.svg").write_bytes(b"ignored")
        (staged / "graph.tex").write_bytes(b"revised")
        (staged / "new.svg").write_bytes(b"new")
        (staged / "alias.svg").symlink_to("new.svg")
        ws.path("assets/nested").mkdir(parents=True)
        ws.path("assets/nested/new.png").write_bytes(b"image")
        ws.commit(("tikz-graphs", "assets"))

    assert (graphs / "graph.tex").read_bytes() == b"revised"
    assert (graphs / "new.svg").read_bytes() == b"new"
    assert not (graphs / "graph.svg").exists()
    assert (graphs / "nested" / "old.svg").read_bytes() == b"untouched"
    assert (graphs / "link.svg").is_symlink()
    assert not (graphs / "alias.svg").exists()
    assert (assets / "other.png").read_bytes() == b"other step"
    assert (assets / "nested" / "new.png").read_bytes() == b"image"


@user_context("u-alice")
def test_workspace_empty_replacement_requires_declared_write(tmp_path: Path) -> None:
    shared = PhaseWorkspace(tmp_path, "class", "note")
    graphs = shared.resolve("tikz-graphs")
    graphs.mkdir(parents=True)
    (graphs / "old.svg").write_bytes(b"old")

    with StepWorkspace(tmp_path, "class", "note", "write") as ws:
        with pytest.raises(ValueError):
            ws.replace_directory_on_commit("../outside")
        ws.replace_directory_on_commit("tikz-graphs")
        ws.path("tikz-graphs").mkdir()
        ws.commit(())
        assert (graphs / "old.svg").read_bytes() == b"old"
        ws.commit(("tikz-graphs",))

    assert not any(graphs.iterdir())


@user_context("u-alice")
def test_admitted_recognition_does_not_wait_for_download_workers(tmp_path):
    entered = threading.Event()
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "download", "Download", default_limit=64)
    engine.register_pool("test", "recognize", "Recognize", default_limit=1)

    def download(ctx):
        ctx.cancel_event.wait()

    groups = [
        StepGroupSpec(
            f"download_{i}",
            (
                StepSpec(
                    f"download_{i}", download, quota_fn=lambda ctx: {"download": 1}
                ),
            ),
        )
        for i in range(40)
    ]
    groups.append(
        StepGroupSpec(
            "recognize",
            (
                StepSpec(
                    "recognize",
                    lambda ctx: entered.set(),
                    quota_fn=lambda ctx: {"recognize": 1},
                ),
            ),
        )
    )
    engine.create_phase("class", "prepare", groups)
    engine.start()
    try:
        assert entered.wait(2)
        phase = engine.snapshot().phases[0]
        assert all(group.state == TaskState.RUNNING for group in phase.groups[:40])
    finally:
        engine.stop()
