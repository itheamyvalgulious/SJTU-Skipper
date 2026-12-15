from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from core.scheduler import (
    CancellationEvent,
    FileSpec,
    PhaseResources,
    Scope,
    StepContext,
    StepWorkspace,
)
from plugins.manim.lecture_video import contracts, service
from plugins.manim.log import GenerationLog, activity, capture
from plugins.manim.model import EDITOR_ROLE, MANIM_ROLE, REVIEW_ROLE
from tests.test_manim_scene_contracts import BOARD, OUTLINE
from tests.test_manim_web import catalog


@pytest.fixture
def generation(tmp_path, monkeypatch):
    root = tmp_path / "users/u/classes/c/phases"
    note = root / "note/note_knowledge.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(b"abc")
    output = root / "manim"
    output.mkdir()
    for name in service.MEDIA:
        (output / name).write_bytes(b"old")
    run = tmp_path / "resume"

    def context():
        workspace = StepWorkspace(
            tmp_path,
            "c",
            "manim",
            "generate",
            (FileSpec(phase="note", path=note.name),),
            user_id="u",
        ).prepare()
        return StepContext(
            "u",
            Scope(id="c"),
            "manim",
            "generate",
            "generate",
            workspace,
            None,
            CancellationEvent(),
            Mock(),
            PhaseResources(),
            quota={"manim": 2},
        )

    monkeypatch.setattr(service, "check_runtime", Mock(return_value={}))
    board = BOARD.split("## C03")[0].replace(": 40", ": 120")
    course = contracts.outline(OUTLINE, 1)
    monkeypatch.setattr(
        service,
        "plan",
        Mock(return_value=(course, contracts.storyboard(board, 1, course))),
    )
    monkeypatch.setattr(service, "check_video", Mock(return_value=[]))

    def compose(cues, directory, *, ctx):
        for name in service.MEDIA:
            (directory / name).write_bytes(bytes(cue["index"] for cue in cues))

    monkeypatch.setattr(service, "compose", compose)
    return context, run, note, output


def execute(ctx, run, render, rounds=3):
    data = catalog()
    for role in (EDITOR_ROLE, REVIEW_ROLE):
        data["roles"][role] = data["roles"][MANIM_ROLE]
    agents = Mock()
    agents.settings.get.return_value = rounds

    def produce(scene, inputs, work, ctx, *, roles, max_rounds):
        assert len(inputs["neighbors"]) == 1
        timing = (
            "Duration: 120\n### Sections\n"
            + dict(contracts.blocks(scene["markdown"], 3))["Sections"]
        )
        return timing, render(scene, inputs, work, ctx)

    agents.generate_scene = produce
    llm = Mock()
    llm.call.return_value = data
    service.generate(ctx, llm, run, agents)


def test_single_slot(generation):
    factory, run, _, output = generation
    ctx = factory()
    ctx.quota["manim"] = 1
    with pytest.raises(ValueError):
        execute(ctx, run, None, -1)
    order = []

    def render(scene, *args):
        order.append(scene["id"])
        return [{"index": len(order)}]

    execute(ctx, run, render, 0)
    ctx.workspace.commit(service.MEDIA)
    ctx.resources.finish(success=True)
    assert order == ["C01", "C02"]
    assert (output / "video.mp4").read_bytes() == bytes([1, 2])


@pytest.mark.parametrize("failure", ["source", "cancel", "commit", "first_publish"])
def test_publication(generation, monkeypatch, failure):
    factory, run, note, output = generation
    ctx = factory()
    if failure == "first_publish":
        for path in output.iterdir():
            path.unlink()

    def render(scene, *args):
        index = int(scene["id"][1:])
        if index == 1:
            if failure == "source":
                note.write_bytes(b"changed")
            elif failure == "cancel":
                ctx.cancel_event.set()
        return [{"index": index}]

    publish = ctx.workspace._publish_file

    def fail(source, target):
        if target.name == "video.mp4":
            raise OSError
        publish(source, target)

    monkeypatch.setattr(ctx.workspace, "_publish_file", fail)
    with pytest.raises(
        {"cancel": CancelledError, "source": RuntimeError}.get(failure, OSError)
    ):
        execute(ctx, run, render)
        ctx.workspace.commit(service.MEDIA)
    ctx.resources.finish(success=False)
    assert run.exists()
    if failure == "first_publish":
        assert not list(output.iterdir())
    else:
        assert [(output / name).read_bytes() for name in service.MEDIA] == [
            b"old",
            b"old",
        ]


def test_resume(generation, monkeypatch):
    factory, run, _, output = generation
    finished = Event()
    calls = []

    def render(scene, inputs, work, ctx):
        index = int(scene["id"][1:])
        cache = work / str(index)
        if not cache.exists():
            if index == 1:
                assert finished.wait(3)
            calls.append(index)
            if index == 1 and calls.count(index) == 1:
                raise InterruptedError
            cache.write_bytes(bytes([index]))
            finished.set()
        return [{"index": cache.read_bytes()[0]}]

    ctx = factory()
    with pytest.raises(InterruptedError):
        execute(ctx, run, render)
    ctx.resources.finish(success=False)
    ctx = factory()
    execute(ctx, run, render)
    ctx.workspace.commit(service.MEDIA)
    ctx.resources.finish(success=True)
    assert calls == [2, 1, 1]
    assert not run.exists()
    assert {p.name: p.read_bytes() for p in output.iterdir()} == {
        name: bytes([1, 2]) for name in service.MEDIA
    }


def test_parallel_timeline(generation, monkeypatch):
    factory, run, _, output = generation
    ctx = factory()
    log = GenerationLog(ctx, "run", Mock())
    first, both, release, finished, resume = (Event() for _ in range(5))

    def render(scene, *args):
        index = int(scene["id"][1:])
        if index == 2:
            assert first.wait(5)
        with activity("scene-edit", model=True) as block:
            block.append(f"A{index}")
            if index == 1:
                first.set()
                assert resume.wait(5)
            else:
                both.set()
                assert release.wait(5)
            block.finish(f"A{index}B")
        if index == 2:
            finished.set()
        return [{"index": index}]

    def generate():
        with capture(log):
            execute(ctx, run, render)

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(generate)
        try:
            assert both.wait(5)
            live = log.snapshot()
            assert live["blocks"][0]["name"] == "runtime"
            streams = live["blocks"][1:]
            assert [(b["scene_id"], b["text"], b["status"]) for b in streams] == [
                ("C01", "A1", "streaming"),
                ("C02", "A2", "streaming"),
            ]
            release.set()
            assert finished.wait(5)
            (second,) = log.snapshot(live["cursor"])["blocks"]
            assert second["id"] == streams[1]["id"]
            assert second["status"] == "completed"
            assert second["text"] == "A2B"
        finally:
            release.set()
            resume.set()
        task.result(timeout=5)
    changes = log.snapshot(live["cursor"])
    assert [(b["name"], b["scene_id"], b["text"]) for b in changes["blocks"]] == [
        ("scene-edit", "C01", "A1B"),
        ("scene-edit", "C02", "A2B"),
        ("compose", None, ""),
        ("acceptance", None, ""),
    ]
    assert [b["id"] for b in changes["blocks"][:2]] == [
        b["id"] for b in live["blocks"][1:]
    ]
    assert all(b["status"] == "completed" for b in changes["blocks"])
    assert log.snapshot(changes["cursor"])["blocks"] == []
    ctx.workspace.commit(service.MEDIA)
    ctx.resources.finish(success=True)
    assert (output / "video.mp4").read_bytes() == bytes([1, 2])
