from __future__ import annotations

import stat
import threading
import time
from pathlib import Path

import pytest

from core.scheduler import (
    FileSpec,
    PhaseDep,
    PhaseKey,
    PhaseWorkspace,
    SchedulerEngine,
    Scope,
    StepGroupSpec,
    StepSpec,
    TaskState,
)


def _wait_until(predicate, timeout: float = 4.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for scheduler condition")


def test_fair_round_robin_across_users_and_strict_intra_user_order(
    tmp_path: Path,
) -> None:
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "llm", "LLM", default_limit=1)

    execution_order: list[tuple[str, str]] = []
    first_started = threading.Event()
    gate = threading.Event()

    def make_runner(uid: str, cid: str, *, hold: bool = False):
        def _run(_ctx):
            execution_order.append((uid, cid))
            if hold:
                first_started.set()
                assert gate.wait(3.0)

        return _run

    # Alice enqueues 3 phases; the first holds the single global LLM slot while Bob enqueues 1 phase.
    for idx, cid in enumerate(("a1", "a2", "a3")):
        engine.create_phase(
            cid,
            "note",
            [
                StepGroupSpec(
                    "g",
                    (
                        StepSpec(
                            "s",
                            make_runner("u-alice", cid, hold=(idx == 0)),
                            quota_fn=lambda _c: {"llm": 1},
                        ),
                    ),
                )
            ],
            user_id="u-alice",
        )

    engine.start()
    try:
        _wait_until(first_started.is_set)
        engine.create_phase(
            "b1",
            "note",
            [
                StepGroupSpec(
                    "g",
                    (
                        StepSpec(
                            "s",
                            make_runner("u-bob", "b1"),
                            quota_fn=lambda _c: {"llm": 1},
                        ),
                    ),
                )
            ],
            user_id="u-bob",
        )
        gate.set()
        _wait_until(lambda: len(execution_order) == 4)

        # Round-robin: after u-alice's a1 finishes, u-bob's b1 gets the next turn before a2 & a3!
        assert execution_order == [
            ("u-alice", "a1"),
            ("u-bob", "b1"),
            ("u-alice", "a2"),
            ("u-alice", "a3"),
        ]
    finally:
        gate.set()
        engine.stop()


def test_cross_scope_await_non_cascading_and_readonly_filespec(
    tmp_path: Path,
) -> None:
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "work", "Work", default_limit=2)

    uid = "u-student"
    c1_gate = threading.Event()
    c1_started = threading.Event()
    semester_result: dict[str, object] = {}

    def run_c1(ctx):
        c1_started.set()
        assert c1_gate.wait(3.0)
        ctx.workspace.path("summary.md").write_text("Class 1 Theorem", encoding="utf-8")

    def run_c2_fail(_ctx):
        raise RuntimeError("Class 2 media corrupted")

    def run_c3(ctx):
        ctx.workspace.path("summary.md").write_text("Class 3 Proof", encoding="utf-8")

    # c1 will be cancelled, c2 will fail, c3 will succeed
    prepare = engine.create_phase(
        Scope(kind="class", id="c1"),
        "prepare",
        [
            StepGroupSpec(
                "g",
                (
                    StepSpec(
                        "s",
                        run_c1,
                        writes=("summary.md",),
                        quota_fn=lambda _c: {"work": 1},
                    ),
                ),
            )
        ],
        user_id=uid,
    )
    # Intra-scope hard dependency: cancelling c1/prepare MUST cascade-cancel c1/note
    note_ran = []
    engine.create_phase(
        Scope(kind="class", id="c1"),
        "note",
        [StepGroupSpec("g", (StepSpec("s", lambda _c: note_ran.append(True)),))],
        depends_on=[PhaseDep(key=prepare.key)],
        user_id=uid,
    )
    engine.create_phase(
        Scope(kind="class", id="c2"),
        "prepare",
        [
            StepGroupSpec(
                "g",
                (StepSpec("s", run_c2_fail, quota_fn=lambda _c: {"work": 1}),),
            )
        ],
        user_id=uid,
    )
    engine.create_phase(
        Scope(kind="class", id="c3"),
        "prepare",
        [
            StepGroupSpec(
                "g",
                (
                    StepSpec(
                        "s",
                        run_c3,
                        writes=("summary.md",),
                        quota_fn=lambda _c: {"work": 1},
                    ),
                ),
            )
        ],
        user_id=uid,
    )

    cross_read_c1 = FileSpec(
        scope=Scope(kind="class", id="c1"), phase="prepare", path="summary.md"
    )
    cross_read_c3 = FileSpec(
        scope=Scope(kind="class", id="c3"), phase="prepare", path="summary.md"
    )

    def run_semester(ctx):
        p1 = ctx.workspace.read_path(cross_read_c1)
        p3 = ctx.workspace.read_path(cross_read_c3)
        semester_result["c1_exists"] = p1.exists()
        semester_result["c3_text"] = p3.read_text(encoding="utf-8")
        semester_result["c3_mode"] = stat.S_IMODE(p3.stat().st_mode)
        ctx.workspace.path("review.md").write_text(
            f"# Review\n{semester_result['c3_text']}\n", encoding="utf-8"
        )

    course_scope = Scope(kind="course", id="math-101")
    engine.create_phase(
        course_scope,
        "semester",
        [
            StepGroupSpec(
                "write",
                (
                    StepSpec(
                        "write",
                        run_semester,
                        reads=(cross_read_c1, cross_read_c3),
                        writes=("review.md",),
                        quota_fn=lambda _c: {"work": 1},
                    ),
                ),
            )
        ],
        depends_on=[
            PhaseDep(
                key=PhaseKey(
                    user_id=uid, scope=Scope(kind="class", id=cid), phase="prepare"
                ),
                mode="await",
            )
            for cid in ("c1", "c2", "c3")
        ],
        user_id=uid,
    )

    engine.start()
    try:
        _wait_until(c1_started.is_set)
        # Cancel c1/prepare -> cascades to hard-dependent c1/note, does NOT cancel await-dependent course:math-101/semester
        engine.cancel_phase(Scope(kind="class", id="c1"), "prepare", user_id=uid)
        c1_gate.set()

        _wait_until(
            lambda: any(
                p.scope == course_scope
                and p.phase == "semester"
                and p.state == TaskState.COMPLETED
                for p in engine.user_snapshot(uid).phases
            )
        )

        phases = {
            (p.scope.kind, p.scope.id, p.phase): p
            for p in engine.user_snapshot(uid).phases
        }
        assert phases[("class", "c1", "prepare")].meta.get("cancelled") is True
        assert phases[("class", "c1", "note")].meta.get("cancelled") is True
        assert note_ran == []
        assert any(
            s.error for g in phases[("class", "c2", "prepare")].groups for s in g.steps
        )
        assert not phases[("course", "math-101", "semester")].meta.get("cancelled")
        assert semester_result == {
            "c1_exists": False,
            "c3_text": "Class 3 Proof",
            "c3_mode": 0o444,
        }
        published = PhaseWorkspace(
            tmp_path, course_scope, "semester", user_id=uid
        ).resolve("review.md")
        assert published.read_text(encoding="utf-8") == "# Review\nClass 3 Proof\n"

        # Cross-user dependency creation is strictly forbidden
        with pytest.raises(PermissionError):
            engine.create_phase(
                Scope(kind="course", id="other"),
                "semester",
                (),
                depends_on=[
                    PhaseDep(
                        key=PhaseKey(
                            user_id="u-other",
                            scope=Scope(kind="class", id="c3"),
                            phase="prepare",
                        ),
                        mode="await",
                    )
                ],
                user_id=uid,
            )
    finally:
        c1_gate.set()
        engine.stop()


def test_cancel_await_downstream_does_not_cancel_upstream_and_persists_state(
    tmp_path: Path,
) -> None:
    engine = SchedulerEngine(tmp_path)
    engine.register_pool("test", "work", "Work", default_limit=1)
    uid = "u-persist"
    started = threading.Event()
    gate = threading.Event()

    def run_up(ctx):
        started.set()
        assert gate.wait(3.0)
        ctx.workspace.path("ok.txt").write_text("done", encoding="utf-8")

    engine.create_phase(
        Scope(kind="class", id="lec1"),
        "prepare",
        [
            StepGroupSpec(
                "g",
                (
                    StepSpec(
                        "s",
                        run_up,
                        writes=("ok.txt",),
                        quota_fn=lambda _c: {"work": 1},
                    ),
                ),
            )
        ],
        user_id=uid,
    )
    engine.create_phase(
        Scope(kind="course", id="crs1"),
        "semester",
        [StepGroupSpec("g", (StepSpec("s", lambda _c: None),))],
        depends_on=[
            PhaseDep(
                key=PhaseKey(
                    user_id=uid,
                    scope=Scope(kind="class", id="lec1"),
                    phase="prepare",
                ),
                mode="await",
            )
        ],
        user_id=uid,
    )

    engine.start()
    try:
        _wait_until(started.is_set)
        # Cancel downstream course semester review while upstream class prepare is running
        engine.cancel_phase(Scope(kind="course", id="crs1"), "semester", user_id=uid)
        gate.set()
        _wait_until(
            lambda: any(
                p.scope.id == "lec1" and p.state == TaskState.COMPLETED
                for p in engine.user_snapshot(uid).phases
            )
        )
        phases = {
            (p.scope.kind, p.scope.id, p.phase): p
            for p in engine.user_snapshot(uid).phases
        }
        assert not phases[("class", "lec1", "prepare")].meta.get("cancelled")
        assert phases[("course", "crs1", "semester")].meta.get("cancelled") is True
    finally:
        gate.set()
        engine.stop()

    # Reload SchedulerEngine from scheduler_state.json and verify dual-scope restoration
    reloaded = SchedulerEngine(tmp_path)
    snap = reloaded.user_snapshot(uid)
    assert {(p.scope.kind, p.scope.id, p.phase) for p in snap.phases} == {
        ("class", "lec1", "prepare"),
        ("course", "crs1", "semester"),
    }
