import json
import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from types import SimpleNamespace

import pytest

from core.context import require_user_id, user_context
from core.scheduler import GroupChannel, PhaseWorkspace, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.notes.prompts import NOTE_HEADERS


@pytest.fixture(autouse=True)
def progress_clock(monkeypatch):
    with user_context("live-user"):
        _set_progress_clock(monkeypatch)
        yield


def _set_progress_clock(monkeypatch):
    ticks = count(1)
    monkeypatch.setattr(
        "core.scheduler.models.time",
        SimpleNamespace(monotonic=lambda: next(ticks)),
    )


def publish(ctx, tmp_path, stream, end, *, text="", final=False):
    filename = "transcript.jsonl" if stream == "stt" else "visual.jsonl"
    path = PhaseWorkspace(tmp_path, "lecture", "prepare").resolve(filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    if text:
        with path.open("a") as handle:
            handle.write(
                json.dumps({"start": end - 1, "end": end, "text": text}) + "\n"
            )
    ctx.events.emit(
        f"{stream}.updated",
        user_id=require_user_id(),
        class_id="lecture",
        end=end,
        final=final,
    )
    assert ctx.events.flush()


def test_live_chunks_publish_before_eof_and_flush_tail(
    note_env, reader, tmp_path, request
):
    pipeline, ctx, agent, _ = note_env
    step = pipeline.live_step(
        {
            "user_id": require_user_id(),
            "class_id": "lecture",
            "notes_chunk_seconds": 10,
        },
        object(),
        object(),
    )
    first = threading.Event()
    ctx.events.on("reader.updated", lambda event: first.set())
    ctx.events.start()
    request.addfinalizer(ctx.events.stop)
    progress = []
    with StepWorkspace(tmp_path, "lecture", "prepare", step.id) as workspace:
        context = StepContext(
            workspace.user_id,
            workspace.scope,
            "prepare",
            step.id,
            "live_stream",
            workspace,
            GroupChannel(),
            CancellationEvent(),
            progress_reporter=progress.append,
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(step.runner, context)
            try:
                publish(ctx, tmp_path, "stt", 10, text="First spoken proof")
                assert agent.sessions == []
                publish(ctx, tmp_path, "vlm", 10, text="First board")
                assert first.wait(2), "Live chunk was not published before EOF"
                documents = reader.list_documents("lecture")
                assert {item["path"] for item in documents["chunks"]} == {
                    f"chunks/0000/{name}" for name in NOTE_HEADERS
                }
                assert not future.done()
                publish(ctx, tmp_path, "stt", 15, text="Tail spoken proof", final=True)
                publish(ctx, tmp_path, "vlm", 15, final=True)
                future.result(timeout=2)
                assert progress[-1] == {"completed": 15, "total": 15, "unit": "seconds"}
                assert {item["completed"] for item in progress} == {0, 10, 15}
                assert len(agent.sessions) == 2
                assert len(reader.list_documents("lecture")["chunks"]) == 2 * len(
                    NOTE_HEADERS
                )
                chunks = reader.list_documents("lecture")["chunks"]
                assert {(item["start"], item["end"]) for item in chunks} == {
                    (0, 10),
                    (10, 15),
                }
            finally:
                context.cancel_event.set()


def test_live_notes_reuse_published_chunks_after_restart(note_env, tmp_path):
    pipeline, ctx, agent, _ = note_env
    root = PhaseWorkspace(tmp_path, "lecture", "prepare")
    for name in NOTE_HEADERS:
        path = root.resolve(f"chunks/0000/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Completed previous chunk")
    previous = {
        name: root.resolve(f"chunks/0000/{name}").read_bytes() for name in NOTE_HEADERS
    }
    step = pipeline.live_step(
        {
            "user_id": require_user_id(),
            "class_id": "lecture",
            "notes_chunk_seconds": 10,
        },
        object(),
        None,
    )
    publish(ctx, tmp_path, "stt", 15, text="Remaining proof", final=True)
    with StepWorkspace(tmp_path, "lecture", "prepare", step.id) as workspace:
        step.runner(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                step.id,
                "live_stream",
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
        )
    assert len(agent.sessions) == 1
    assert {
        name: root.resolve(f"chunks/0000/{name}").read_bytes() for name in NOTE_HEADERS
    } == previous
    assert all(root.resolve(f"chunks/0001/{name}").is_file() for name in NOTE_HEADERS)


def test_live_cancellation_wakes_without_flushing_incomplete_chunk(note_env, tmp_path):
    pipeline, ctx, agent, _ = note_env
    step = pipeline.live_step(
        {
            "user_id": require_user_id(),
            "class_id": "lecture",
            "notes_chunk_seconds": 10,
        },
        object(),
        None,
    )
    cancel = CancellationEvent()
    with (
        StepWorkspace(tmp_path, "lecture", "prepare", step.id) as workspace,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = pool.submit(
            step.runner,
            StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                step.id,
                "live_stream",
                workspace,
                GroupChannel(),
                cancel,
            ),
        )
        publish(ctx, tmp_path, "stt", 5, text="Incomplete proof")
        cancel.set()
        future.result(timeout=2)
    assert agent.sessions == []
    assert not PhaseWorkspace(tmp_path, "lecture", "prepare").resolve("chunks").exists()


def test_silent_live_intervals_complete_without_agent_calls(note_env, tmp_path):
    pipeline, ctx, agent, _ = note_env
    step = pipeline.live_step(
        {
            "user_id": require_user_id(),
            "class_id": "lecture",
            "notes_chunk_seconds": 10,
        },
        object(),
        None,
    )
    publish(ctx, tmp_path, "stt", 15, final=True)
    progress = []
    with StepWorkspace(tmp_path, "lecture", "prepare", step.id) as workspace:
        step.runner(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                step.id,
                "live_stream",
                workspace,
                GroupChannel(),
                CancellationEvent(),
                progress_reporter=progress.append,
            )
        )
    assert agent.sessions == []
    assert progress == [
        {"completed": value, "total": 15, "unit": "seconds"} for value in (0, 10, 15)
    ]
    root = PhaseWorkspace(tmp_path, "lecture", "prepare")
    for index in range(2):
        for name, header in NOTE_HEADERS.items():
            assert root.resolve(f"chunks/{index:04d}/{name}").read_text() == header
