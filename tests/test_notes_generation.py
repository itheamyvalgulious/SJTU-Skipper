from plugins.notes.material import chunk_material

import queue
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from core.streams import StreamHub, StreamKind
from core.agent_types import (
    AgentEventType,
    AgentRole,
    AgentSessionInfo,
    AgentToolName,
    ExecutionBlockKind,
    ExecutionBlockStatus,
    ExecutionRole,
    ExecutionStatus,
)
from plugins.notes.types import (
    ChunkState,
    ContinuationStage,
    GenerationState,
    NotePhase,
    NotePublication,
    NoteTaskKind,
)
from core.ui import BlockType
from plugins.notes.pipeline import NotesPipeline
from plugins.notes.prompts import NOTE_HEADERS, SOURCE_FILENAME
from tests.support import FakeLLM, FakeSettings


def test_read_log_ignores_partial_trailing_line(tmp_path):
    from core.class_material import read_log

    path = tmp_path / "transcript.jsonl"
    path.write_text(
        '{"start": 0, "end": 1, "text": "ok"}\n{"start": 1, "end": 2, "text": "partial',
        encoding="utf-8",
    )
    assert [record["text"] for record in read_log(path)] == ["ok"]

    path.write_text(
        '{"start": 0, "end": 1, "text": "ok"}\n'
        "not-json\n"
        '{"start": 2, "end": 3, "text": "later"}\n',
        encoding="utf-8",
    )
    assert [record["text"] for record in read_log(path)] == ["ok", "later"]


def test_visual_gap_survives_reload(tmp_path):
    import json
    from core.events import Event
    from core.class_material import collect_material, render
    from core.coverage import CoverageStore
    from core.media import MediaKind

    hub = StreamHub()
    session = hub.start_session("visual-gap")
    root = tmp_path / "sessions" / session.session_id
    root.mkdir(parents=True)
    detail = {"code": "thinking_loop", "message": "Repeated board", "attempts": 3}
    (root / "visual.jsonl").write_text(
        json.dumps({"start": 5, "end": 10, "error": detail}) + "\n"
    )
    ctx = SimpleNamespace(data_dir=tmp_path, streams=hub)
    source = render(collect_material(ctx, session.session_id))
    assert "[5.000s-10.000s] 板书识别缺口" in source
    assert "Repeated board" in source
    assert list(session.visual) == []
    for _ in range(2):
        pipeline = NotesPipeline()
        pipeline.ctx = ctx
        pipeline.sessions = {}
        pipeline.condition = threading.Condition()
        pipeline._event(
            Event(
                "stream.sealed",
                {
                    "session_id": session.session_id,
                    "stream": StreamKind.VISUAL,
                    "error": {
                        "start": 5,
                        "end": 10,
                        "error": detail["message"],
                        "code": detail["code"],
                        "attempts": 3,
                    },
                },
                0,
                0,
            )
        )
        assert len(pipeline._state(session.session_id)["errors"]) == 1
    CoverageStore(tmp_path, session.session_id).mark(MediaKind.VIDEO, 5, 10)
    with note_pipeline(
        tmp_path, lambda *_: pytest.fail("No note agent required")
    ) as env:
        assert not env.pipeline.status(session.session_id)["errors"]
    assert not collect_material(ctx, session.session_id)


def test_gap_reaches_chunk_and_final_source(tmp_path):
    import json

    sources = []

    def run(session, instruction):
        assert "给出可验证的替代推导" in session.system_prompt
        if session.role == "note_writer":
            review = session.meta["review"]
            assert "给出可验证的替代推导" in review["system"]
            assert (
                "不得仅因课堂来源未记录同样的步骤或证明方法而判错" in review["prompt"]
            )
        sources.append(
            {
                name: session.workspace.text(name)
                for name in session.workspace.names
                if name in ("source.md", SOURCE_FILENAME)
            }
        )
        write_notes(session, "Known theorem")
        return note_result(review_passed=True)

    with note_pipeline(tmp_path, run, settings={"notes.review_enabled": True}) as env:
        session = env.hub.start_session("gap-source")
        root = tmp_path / "sessions" / session.session_id
        root.mkdir(parents=True, exist_ok=True)
        (root / "visual.jsonl").write_text(
            json.dumps(
                {
                    "start": 2,
                    "end": 4,
                    "error": {
                        "code": "thinking_loop",
                        "message": "Repeated board",
                        "attempts": 3,
                    },
                }
            )
            + "\n"
        )
        session.transcript.append("Expand the square of x plus one", start=0, end=10)
        session.visual.append("y = (x+1)^2", start=0, end=2)
        session.visual.append("y = x^2 + 2x + 1", start=4, end=6)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        env.hub.seal_text(session.session_id, StreamKind.VISUAL, 10, final=True)
        assert env.pipeline.finalize(session.session_id)
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        chunk_sources = [
            entry["source.md"] for entry in sources if "source.md" in entry
        ]
        final_source = env.pipeline.source_path(session.session_id).read_text()
        assert chunk_sources
        for source in (*chunk_sources, final_source):
            assert "[2.000s-4.000s] 板书识别缺口" in source
            assert "(x+1)^2" in source
            assert "x^2 + 2x + 1" in source


def test_fill_material_uses_class_directory(tmp_path):
    import json
    from core.class_material import collect_material, render

    primary = tmp_path / "sessions" / "primary"
    primary.mkdir(parents=True)
    (primary / "meta.json").write_text(
        json.dumps(
            {
                "session_id": "primary",
                "meta": {"fill_for": "primary"},
            }
        )
    )
    (primary / "visual.jsonl").write_text(
        json.dumps(
            {
                "start": 22,
                "end": 24,
                "error": {
                    "code": "thinking_loop",
                    "message": "Repeated board",
                    "attempts": 3,
                },
            }
        )
        + "\n"
    )
    records = collect_material(
        SimpleNamespace(data_dir=tmp_path, streams=StreamHub()), "primary"
    )
    assert len(records) == 1
    assert records[0]["origin"] == "primary"
    assert "[22.000s-24.000s] 板书识别缺口" in render(records)


def test_execution_blocks_and_review_invalidation():
    import json
    from core.events import Event
    from plugins.notes.view import note_log_blocks

    pipeline = object.__new__(NotesPipeline)
    pipeline.condition = threading.Condition()
    pipeline.sessions = {}
    task = {
        "id": "notes-agent:writer",
        "label": "Writer",
        "agent_step": 0,
        "agents": {
            "main": pipeline._execution_agent(
                "main", ExecutionRole.WRITER, "Writer", "model"
            )
        },
    }
    pipeline.agent_tasks = {"writer": task}
    pipeline.ctx = SimpleNamespace(ui=SimpleNamespace(refresh=lambda reason: None))

    def emit(name, **payload):
        pipeline._agent_event(Event(name, {"session_id": "writer", **payload}, 0, 0))

    thinking = {
        "id": "thinking",
        "kind": ExecutionBlockKind.THINKING,
        "text": "Reason",
        "status": ExecutionBlockStatus.STREAMING,
    }
    tool = {
        "id": "tool",
        "kind": ExecutionBlockKind.TOOL,
        "name": "read",
        "arguments": {"path": "note_knowledge.md"},
        "status": ExecutionBlockStatus.RUNNING,
    }
    emit(AgentEventType.EXECUTION, block=thinking, metrics={"context_tokens": 12})
    emit(AgentEventType.EXECUTION, block=tool)
    full_text = "Full reasoning\n" * 1000
    completed = {
        **thinking,
        "text": full_text,
        "status": ExecutionBlockStatus.COMPLETED,
        "seconds": 2,
    }
    emit(
        AgentEventType.EXECUTION,
        block=completed,
        metrics={"llm_seconds": 2, "output_tokens": 10, "tokens_per_second": 5},
    )
    emit(AgentEventType.EXECUTION, metrics={"tool_seconds": 1})
    main = task["agents"]["main"]
    assert main["blocks"] == [completed, tool]
    assert main["context_tokens"] == 12
    assert main["tool_seconds"] == 1
    assert main["llm_seconds"] == 2
    assert main["output_tokens"] == 10
    assert main["tokens_per_second"] == 5

    def reviewer(**payload):
        emit(
            AgentEventType.REVIEWER,
            reviewer_id="coverage",
            role="note_review",
            round=1,
            **payload,
        )

    reviewer(finished=False)
    reviewer(
        event=AgentEventType.EXECUTION,
        block=completed,
        metrics={"model": "review-model"},
    )
    report = {
        "correct": True,
        "explanation": "Covered",
        "findings": [],
    }
    reviewer(finished=True, content=json.dumps(report))
    child = task["agents"]["coverage"]
    assert child["review_passed"] is True
    assert child["model"] == "review-model"
    assert child["blocks"][0] == completed
    assert child["blocks"][1]["kind"] == ExecutionBlockKind.REVIEW
    assert child["blocks"][1]["report"] == report
    emit(AgentEventType.FILE, file="note_knowledge.md")
    assert child["review_passed"] is False
    blocks = note_log_blocks({"session_id": "lecture", "tasks": [task], "error": ""})
    assert blocks == [
        {
            "type": BlockType.AGENT_ACTIVITY,
            "send_action": "notes.message",
            "send_values": {"session_id": "lecture"},
            "id": "lecture",
            "agents": list(task["agents"].values()),
        }
    ]
    assert all(
        "history" not in card and "activity" not in card for card in blocks[0]["agents"]
    )
    reviewer(finished=True)
    assert child["status"] == ExecutionStatus.COMPLETED
    assert child["review_passed"] is False
    assert child["blocks"][1]["report"] == report


@pytest.mark.parametrize("correct", [True, False])
def test_review_replaces_only_final_output(correct):
    import json
    from core.events import Event

    pipeline = NotesPipeline()
    pipeline.condition = threading.Condition()
    pipeline.ctx = SimpleNamespace(ui=SimpleNamespace(refresh=lambda reason: None))
    task = {"agents": {}, "label": "Writer"}
    pipeline.agent_tasks = {"writer": task}

    def emit(round, **payload):
        pipeline._agent_event(
            Event(
                AgentEventType.REVIEWER,
                {
                    "session_id": "writer",
                    "reviewer_id": "reviewer",
                    "role": "note_review",
                    "round": round,
                    **payload,
                },
                0,
                0,
            )
        )

    report = {"correct": correct, "explanation": "Covered", "findings": []}
    content = json.dumps(report)
    for round in (1, 2):
        emit(round, finished=False)
        child = task["agents"]["reviewer"]
        assert child["status"] == ExecutionStatus.RUNNING
        assert child["review_passed"] is False
        for suffix in ("commentary", "output-a", "output-b"):
            emit(
                round,
                event=AgentEventType.EXECUTION,
                block={
                    "id": f"{round}:{suffix}",
                    "kind": ExecutionBlockKind.TEXT,
                    "text": content,
                    "status": ExecutionBlockStatus.COMPLETED,
                },
            )
        emit(
            round,
            finished=True,
            content=content,
            block_ids=[f"{round}:output-a", f"{round}:output-b"],
        )
        assert child["review_passed"] is correct

    assert [block["id"] for block in child["blocks"]] == [
        "1:commentary",
        "reviewer:review:1",
        "2:commentary",
        "reviewer:review:2",
    ]
    assert [block["report"] for block in child["blocks"] if "report" in block] == [
        report,
        report,
    ]
    pipeline._agent_event(Event(AgentEventType.FILE, {"session_id": "writer"}, 0, 0))
    assert child["review_passed"] is False
    assert child["blocks"][1]["report"] == report


@pytest.mark.parametrize("correct", ["true", 1, None])
def test_review_rejects_non_boolean(correct):
    import json
    from core.events import Event

    pipeline = NotesPipeline()
    pipeline.condition = threading.Condition()
    pipeline.ctx = SimpleNamespace(ui=SimpleNamespace(refresh=lambda reason: None))
    task = {"agents": {}, "label": "Writer"}
    pipeline.agent_tasks = {"writer": task}
    pipeline._agent_event(
        Event(
            AgentEventType.REVIEWER,
            {
                "session_id": "writer",
                "reviewer_id": "reviewer",
                "finished": True,
                "round": 1,
                "content": json.dumps({"correct": correct}),
            },
            0,
            0,
        )
    )
    child = task["agents"]["reviewer"]
    assert child["review_passed"] is False
    assert not child["blocks"]


def test_concurrent_chunks_share_one_viewer():
    from plugins.notes.view import note_log_blocks

    tasks = [
        {
            "agents": {
                f"chunk-{index}": {
                    "role": ExecutionRole.CHUNK_WRITER,
                    "label": f"片段 {index}",
                }
            }
        }
        for index in range(3)
    ]
    blocks = note_log_blocks({"session_id": "lecture", "tasks": tasks, "error": ""})
    assert len(blocks) == 1
    assert [agent["role"] for agent in blocks[0]["agents"]] == [
        ExecutionRole.CHUNK_WRITER
    ] * 3


class ScriptedNoteAgent:
    def __init__(self, run):
        self.script = run
        self.sessions = {}
        self.calls = []
        self.follow_ups = []
        self.errors = []
        self.lock = threading.Lock()
        self.active = 0
        self.peak_active = 0
        self.next_id = 0

    def create_session(self, name, **kwargs):
        with self.lock:
            self.next_id += 1
            session_id = str(self.next_id)
            fields = dict(kwargs)
            fields.setdefault("role", AgentRole.DEFAULT)
            session = SimpleNamespace(id=session_id, name=name, **fields)
            self.sessions[session_id] = session
            return AgentSessionInfo(
                id=session_id,
                name=name,
                role=session.role,
                model="fake-model",
            )

    def get_session(self, session_id):
        with self.lock:
            session = self.sessions.get(session_id)
        if session is None:
            return None
        return AgentSessionInfo(
            id=session.id,
            name=session.name,
            role=session.role,
            model="fake-model",
        )

    def session_workspace(self, session_id):
        with self.lock:
            session = self.sessions.get(session_id)
        return None if session is None else session.workspace

    def reset(self, sid):
        assert sid in self.sessions

    def run(self, sid, instruction, *, cancel_event=None, follow_ups=()):
        with self.lock:
            session = self.sessions[sid]
            self.calls.append((session, instruction))
            self.follow_ups.append(list(follow_ups))
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            return self.script(session, instruction)
        except BaseException as exc:
            with self.lock:
                self.errors.append(exc)
            raise
        finally:
            with self.lock:
                self.active -= 1

    def close(self, sid):
        with self.lock:
            del self.sessions[sid]

    def can_resume(self, session_id):
        return True, ""


def note_result(message="done", error=None, review_passed=False):
    return SimpleNamespace(
        error=error, final_message=message, review_passed=review_passed
    )


def lecture_of(session):
    """Lecture session id the pipeline prefixes to its agent-session names."""

    return session.name.split(" ", 1)[0]


def write_notes(session, body):
    for name in NOTE_HEADERS:
        session.workspace.write(name, f"# Notes\n\n{body}\n")
    return note_result()


@contextmanager
def note_pipeline(tmp_path, run, *, settings=None, releases=()):
    from core.events import Event

    callbacks = {}
    updates = queue.Queue()

    def emit(name, **payload):
        for callback in tuple(callbacks.get(name, ())):
            callback(Event(name, payload, 0, 0))

    def on(name, callback, **kwargs):
        callbacks.setdefault(name, []).append(callback)

    agent = ScriptedNoteAgent(run)
    hub = StreamHub(emit=emit)
    values = {
        "notes.chunk_seconds": 10,
        "notes.overlap_seconds": 2,
        "notes.concurrency": 3,
        "notes.review_enabled": False,
    }
    values.update(settings or {})
    config = FakeSettings(values)
    ctx = SimpleNamespace(
        plugin_id="notes",
        llm=FakeLLM(),
        data_dir=tmp_path,
        streams=hub,
        require=lambda name: config if name == "settings" else agent,
        service=lambda name: agent if name == "stt" else None,
        register_service=lambda *args: None,
        events=SimpleNamespace(on=on),
        ui=SimpleNamespace(
            register_task_provider=lambda *args, **kwargs: None,
            register_action=lambda *args, **kwargs: None,
            unregister_action=lambda *args, **kwargs: None,
            refresh=updates.put,
        ),
    )
    pipeline = NotesPipeline()
    pipeline._agent_run = lambda sid, agent_id, instruction, **kwargs: agent.run(
        agent_id, instruction, follow_ups=kwargs.get("follow_ups", ())
    )
    pipeline.setup(ctx)

    def wait_until(predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            remaining = deadline - time.monotonic()
            assert remaining > 0, (pipeline.running_tasks(), agent.errors)
            try:
                updates.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError((pipeline.running_tasks(), agent.errors)) from None

    try:
        yield SimpleNamespace(
            pipeline=pipeline,
            hub=hub,
            agent=agent,
            updates=updates,
            wait_until=wait_until,
        )
    finally:
        for release in releases:
            release.set()
        pipeline.teardown()
    assert not agent.errors
    assert not agent.sessions


def test_overlap_does_not_duplicate_core():
    records = [
        {
            "start": 550,
            "end": 610,
            "text": "long proof",
            "stream": StreamKind.TRANSCRIPT,
        },
        {
            "start": 600,
            "end": 620,
            "text": "continuation",
            "stream": StreamKind.TRANSCRIPT,
        },
        {
            "start": 300,
            "end": 320,
            "text": "board premise",
            "stream": StreamKind.VISUAL,
        },
    ]
    first, _ = chunk_material(records, 0, 600, 60)
    second, context = chunk_material(records, 600, 1200, 60)
    assert [r["text"] for r in first] == ["long proof", "board premise"]
    assert [r["text"] for r in second] == ["continuation"]
    assert {r["text"] for r in context} == {"long proof", "board premise"}


def test_log_and_stream_record_once(tmp_path):
    import json
    from types import SimpleNamespace
    from core.streams import StreamHub
    from core.class_material import collect_material

    hub = StreamHub()
    session = hub.start_session("log-and-stream")
    session.transcript.append("condition", start=1.0001, end=2.0001)
    directory = tmp_path / "sessions" / session.session_id
    directory.mkdir(parents=True)
    (directory / "transcript.jsonl").write_text(
        json.dumps({"start": 1.0, "end": 2.0, "text": "condition"}) + "\n"
    )
    ctx = SimpleNamespace(data_dir=tmp_path, streams=hub)
    assert [r["text"] for r in collect_material(ctx, session.session_id)] == [
        "condition"
    ]


def test_late_visual_window_blocks_chunk():
    from types import SimpleNamespace
    from core.streams import StreamHub
    from plugins.notes.pipeline import NotesPipeline

    hub = StreamHub()
    session = hub.start_session("late-visual-window")
    pipeline = NotesPipeline()
    pipeline.ctx = SimpleNamespace(streams=hub, service=lambda name: object())
    hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 600)
    hub.seal_text(session.session_id, StreamKind.VISUAL, 580)
    before, final = pipeline._readiness(session.session_id, [])
    assert before == 580 and not final
    session.visual.append("late tail", start=580, end=620)
    hub.seal_text(session.session_id, StreamKind.VISUAL, 600)
    before, final = pipeline._readiness(session.session_id, [])
    assert before == 600 and not final
    core, _ = chunk_material(
        [{"start": 580, "end": 620, "text": "late tail", "stream": StreamKind.VISUAL}],
        0,
        600,
        60,
    )
    assert [record["text"] for record in core] == ["late tail"]


def test_disabled_source_does_not_end_lecture():
    from types import SimpleNamespace
    from core.streams import StreamHub
    from plugins.notes.pipeline import NotesPipeline

    hub = StreamHub()
    session = hub.start_session("disabled-source")
    pipeline = NotesPipeline()
    pipeline.ctx = SimpleNamespace(streams=hub, service=lambda name: object())
    hub.set_text_enabled(session.session_id, StreamKind.VISUAL, False)
    hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 600, final=True)
    assert not pipeline._readiness(session.session_id, [])[1]
    session.input_done = True
    assert pipeline._readiness(session.session_id, [])[1]


def test_chunks_publish_in_source_order(tmp_path):
    first_started = threading.Event()
    release_first = threading.Event()
    second_finished = threading.Event()

    def run(session, instruction):
        source = session.workspace.text("source.md")
        if "first-core" in source:
            first_started.set()
            assert release_first.wait(8)
            return write_notes(session, "first-core")
        assert "second-core" in source
        assert "earlier_chunks.md" not in session.workspace
        result = write_notes(session, "second-core")
        second_finished.set()
        return result

    with note_pipeline(tmp_path, run, releases=(release_first,)) as env:
        session = env.hub.start_session("source-order")
        session.transcript.append("first-core", start=0, end=10)
        session.transcript.append("second-core", start=10, end=20)
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 20)
        assert first_started.wait(8)
        assert second_finished.wait(8)
        env.wait_until(
            lambda: env.pipeline.status(session.session_id)["running_chunks"] == 1
        )
        assert env.pipeline.status(session.session_id)["published_end"] == 0
        for path in env.pipeline.draft_paths(session.session_id).values():
            assert "second-core" not in path.read_text()
        release_first.set()
        env.wait_until(
            lambda: env.pipeline.status(session.session_id)["published_end"] == 20
        )
        for path in env.pipeline.draft_paths(session.session_id).values():
            text = path.read_text()
            assert text.count("first-core") == text.count("second-core") == 1
            assert text.index("first-core") < text.index("second-core")


def test_chunk_uses_only_completed_earlier_drafts(tmp_path):
    second_started = threading.Event()
    release_second = threading.Event()
    third_started = threading.Event()

    def run(session, instruction):
        source = session.workspace.text("source.md")
        if "first-source" in source:
            return write_notes(session, "First draft notation")
        if "second-source" in source:
            write_notes(session, "Unfinished second draft")
            second_started.set()
            assert release_second.wait(8)
            return note_result()
        assert "third-source" in source
        name = "earlier_chunks.md"
        assert name in session.workspace.readonly
        earlier = session.workspace.text(name)
        assert "First draft notation" in earlier
        assert "Unfinished second draft" not in earlier
        assert "third-source" not in earlier
        assert "接续未完成的推导" in instruction
        third_started.set()
        return write_notes(session, "Third draft")

    with note_pipeline(tmp_path, run, releases=(release_second,)) as env:
        session = env.hub.start_session("chunk-context")
        sid = session.session_id
        session.transcript.append("first-source", start=0, end=10)
        env.hub.seal_text(sid, StreamKind.TRANSCRIPT, 10)
        env.wait_until(lambda: env.pipeline.status(sid)["published_end"] == 10)
        session.transcript.append("second-source", start=10, end=20)
        env.hub.seal_text(sid, StreamKind.TRANSCRIPT, 20)
        assert second_started.wait(8)
        session.transcript.append("third-source", start=20, end=30)
        env.hub.seal_text(sid, StreamKind.TRANSCRIPT, 30)
        assert third_started.wait(8)
        release_second.set()
        env.wait_until(lambda: env.pipeline.status(sid)["published_end"] == 30)


def test_final_request_survives_busy_chunk(tmp_path):
    chunk_started = threading.Event()
    release_chunk = threading.Event()
    writer_started = threading.Event()
    sources = []

    def run(session, instruction):
        if "source.md" not in session.workspace:
            sources.append(session.workspace.text(SOURCE_FILENAME))
            writer_started.set()
            return write_notes(session, "Complete lecture and short tail")
        source = session.workspace.text("source.md")
        if "initial-core" in source:
            chunk_started.set()
            assert release_chunk.wait(8)
        return write_notes(session, source)

    with note_pipeline(tmp_path, run, releases=(release_chunk,)) as env:
        session = env.hub.start_session("short-tail", meta={"total_media_seconds": 13})
        session.transcript.append("initial-core", start=0, end=10)
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10)
        assert chunk_started.wait(8)
        status = env.pipeline.status(session.session_id)
        assert status["total_chunks"] == 1
        assert status["expected_chunks"] == 2
        assert env.pipeline.finalize(session.session_id)
        assert not env.pipeline.start(session.session_id)
        session.transcript.append("short-tail", start=10, end=13)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 13, final=True)
        assert not writer_started.is_set()
        release_chunk.set()
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        assert len(sources) == 1
        assert "initial-core" in sources[0] and "short-tail" in sources[0]
        assert env.pipeline.status(session.session_id)["published_end"] == 13
        status = env.pipeline.status(session.session_id)
        assert (
            status["completed_chunks"]
            == status["total_chunks"]
            == status["expected_chunks"]
            == 2
        )
        assert "short-tail" in env.pipeline.source_path(session.session_id).read_text()


def test_failed_chunk_keeps_full_final_source(tmp_path):
    writer_started = threading.Event()
    release_writer = threading.Event()
    writer_inputs = {}

    def run(session, instruction):
        if "source.md" in session.workspace:
            write_notes(session, "Rejected partial draft")
            return note_result(error="Chunk generation failed")
        writer_inputs.update(
            (name, session.workspace.text(name))
            for name in session.workspace.names
            if name not in NOTE_HEADERS
        )
        writer_started.set()
        assert release_writer.wait(8)
        return write_notes(session, "Recovered from complete original source")

    with note_pipeline(tmp_path, run, releases=(release_writer,)) as env:
        session = env.hub.start_session("complete-original")
        session.transcript.append(
            "Required theorem and every condition", start=0, end=10
        )
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        assert env.pipeline.finalize(session.session_id)
        assert writer_started.wait(8)
        status = env.pipeline.status(session.session_id)
        assert status["published_end"] == 0
        assert status["errors"]
        assert "Required theorem and every condition" in writer_inputs[SOURCE_FILENAME]
        assert "failed" in writer_inputs["index.md"]
        assert not any(name.startswith("chunk_") for name in writer_inputs)
        assert all(
            "Rejected partial draft" not in text for text in writer_inputs.values()
        )
        assert env.pipeline.source_path(session.session_id) is None
        release_writer.set()
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        assert env.pipeline.status(session.session_id)["errors"]
        assert "Required theorem and every condition" in (
            env.pipeline.source_path(session.session_id).read_text()
        )


def test_final_tasks_keep_session_sources_when_selection_changes(tmp_path):
    both_writers = threading.Barrier(3)
    release_writers = threading.Event()
    writer_sources = {}

    def run(session, instruction):
        sid = lecture_of(session)
        source = session.workspace.text(SOURCE_FILENAME)
        writer_sources[sid] = source
        both_writers.wait(8)
        assert release_writers.wait(8)
        return write_notes(session, source)

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.concurrency": 2, "notes.chunks_enabled": False},
        releases=(release_writers,),
    ) as env:
        lectures = []
        for marker in (
            "First lecture unique condition",
            "Second lecture unique theorem",
        ):
            session = env.hub.start_session(
                f"lecture-{len(lectures) + 1}", meta={"title": marker}
            )
            session.transcript.append(marker, start=0, end=10)
            env.hub.end_session()
            env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
            lectures.append((session.session_id, marker))
            assert env.pipeline.start(session.session_id)
        both_writers.wait(8)
        third = env.hub.start_session(
            "lecture-3", meta={"title": "Unrelated selected lecture"}
        )
        third.transcript.append("Do not copy this third lecture", start=0, end=1)
        from core.navigation import current_navigation

        current_navigation().class_id = third.session_id
        release_writers.set()
        env.wait_until(
            lambda: all(
                env.pipeline.status(sid)["phase"] == NotePhase.PUBLISHED
                for sid, _ in lectures
            )
        )
        for sid, marker in lectures:
            other_marker = next(
                text for other_sid, text in lectures if other_sid != sid
            )
            assert marker in writer_sources[sid]
            assert other_marker not in writer_sources[sid]
            assert "Do not copy" not in writer_sources[sid]
            source = env.pipeline.source_path(sid).read_text()
            assert marker in source and other_marker not in source
            for filename, _ in env.pipeline.note_files(NotePublication.FINAL).values():
                text = (tmp_path / "sessions" / sid / "notes" / filename).read_text()
                assert marker in text
                assert other_marker not in text and "Do not copy" not in text
        assert env.pipeline.source_path(third.session_id) is None
        assert env.agent.peak_active == 2


@pytest.mark.parametrize(
    ("mode", "requirement", "keeps_details"),
    [
        ("default", "不得压缩或省略知识信息", True),
        ("abstract", "可概括或省略非关键步骤", False),
    ],
)
def test_writer_and_reviewer_share_scope(tmp_path, mode, requirement, keeps_details):
    def run(session, instruction):
        reviewer_prompt = session.meta["review"]["system"]
        _, heading, scope = session.system_prompt.partition("## 内容范围：")
        assert requirement in scope
        assert reviewer_prompt.endswith(heading + scope)
        assert "## 课外补充范围：适度延伸" in scope
        for prompt in (session.system_prompt, reviewer_prompt):
            assert ("不得压缩或省略知识信息" in prompt) is keeps_details
        write_notes(session, "Reviewed notes")
        return note_result(review_passed=True)

    settings = {
        "notes.generation_mode": mode,
        "notes.supplement_level": "extend",
        "notes.chunks_enabled": False,
        "notes.review_enabled": True,
    }
    with note_pipeline(tmp_path, run, settings=settings) as env:
        session = env.hub.start_session("reviewed")
        session.transcript.append("Proof with a routine calculation", start=0, end=10)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        assert env.pipeline.finalize(session.session_id)
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"]
                in (NotePhase.PUBLISHED, NotePhase.FAILED)
            )
        )
        status = env.pipeline.status(session.session_id)
        assert status["phase"] == NotePhase.PUBLISHED, env.agent.errors


def test_published_review_survives_restart(tmp_path):
    import json

    with note_pipeline(
        tmp_path, lambda session, instruction: write_notes(session, "Complete lecture")
    ) as env:
        session = env.hub.start_session("published-review")
        session.transcript.append("Definition", start=0, end=10)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        assert env.pipeline.finalize(session.session_id)
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        assert env.pipeline.status(session.session_id)["review_passed"] is True
        root = tmp_path / "sessions" / session.session_id
        (root / "transcript.jsonl").write_text(
            '{"start": 0, "end": 10, "text": "Definition"}\n'
        )
        path = root / "note_work" / "state.json"
        old_state = json.loads(path.read_text())
        del old_state["published_digest"]
        old_state["source_digest"] = "unrelated scheduling digest"
        path.write_text(json.dumps(old_state))
    with note_pipeline(
        tmp_path,
        lambda session, instruction: write_notes(session, "Unexpected regeneration"),
    ) as restored:
        assert restored.pipeline.status(session.session_id)["review_passed"] is True
        assert (
            restored.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
        )
        assert not restored.pipeline.status(session.session_id)["can_update"]
        assert not restored.pipeline.update(session.session_id)


def test_manual_entries_keep_incremental_occurrences(tmp_path):
    sources = []

    def run(session, instruction):
        source = session.workspace.text("source.md")
        sources.append(source)
        return write_notes(session, source)

    with note_pipeline(tmp_path, run) as env:
        session = env.hub.start_session("incremental-occurrences")
        session.transcript.append("Repeated condition")
        env.wait_until(lambda: len(sources) == 1)
        session.transcript.append("Repeated condition")
        env.wait_until(lambda: len(sources) == 2)
        assert all(source.count("Repeated condition") == 1 for source in sources)
        from core.class_material import collect_material

        assert len(collect_material(env.pipeline.ctx, session.session_id)) == 2


def test_lecture_context_uses_target_session(tmp_path):
    hub = StreamHub()
    target = hub.start_session(
        "target-course", meta={"course_name": "Target course", "date": "2026-11-10"}
    )
    hub.start_session("other-course", meta={"course_name": "Other course"})
    pipeline = NotesPipeline()
    pipeline.ctx = SimpleNamespace(streams=hub, data_dir=tmp_path)
    context = pipeline._lecture_context(target.session_id)
    assert "Target course" in context and "2026-11-10" in context
    assert "Other course" not in context


def test_preview_omits_chunk_titles(tmp_path):
    pipeline = NotesPipeline()
    pipeline.ctx = SimpleNamespace(
        data_dir=tmp_path, ui=SimpleNamespace(refresh=lambda _: None)
    )
    pipeline.closed = False
    pipeline.settings = FakeSettings()
    pipeline.sessions = {}
    sid = "lecture"
    state = pipeline._state(sid)
    state["chunks"] = [
        {"index": index, "end": (index + 1) * 10, "state": ChunkState.DONE}
        for index in range(3)
    ]
    for index in range(3):
        directory = pipeline._directory(sid) / "chunks" / str(index)
        directory.mkdir(parents=True)
        for name, header in NOTE_HEADERS.items():
            body = (
                "## 作业\n\n完成练习 1．\n"
                if index == 1 and name == "note_notice.md"
                else ""
            )
            (directory / name).write_text(header + body)
    pipeline._publish_preview(sid)
    text = (tmp_path / "sessions" / sid / "notes" / "chunk_note_notice.md").read_text()
    assert "笔记：通知" not in text
    assert text.count("# 通知\n") == 1
    assert "## 作业\n\n完成练习 1．" in text


def saved_writer(pipeline, sid="lecture"):
    root = pipeline._directory(sid) / "final" / "frozen"
    root.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in (*NOTE_HEADERS, SOURCE_FILENAME, "index.md"):
        path = root / name
        path.write_text(NOTE_HEADERS.get(name, "Frozen source") + "\nSaved body\n")
        files[name] = str(path.relative_to(pipeline._directory(sid)))
    notes = pipeline.ctx.data_dir / "sessions" / sid / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    for name in NOTE_HEADERS:
        (notes / name).write_text("# Published\n\nLatest body\n")
    state = pipeline._state(sid)
    state.update(
        phase=NotePhase.PUBLISHED,
        writer={
            "session_id": "writer",
            "name": "Saved writer",
            "role": "note_writer",
            "system_prompt": "Saved system",
            "tools": [AgentToolName.READ, AgentToolName.WRITE],
            "directory": "final/frozen",
            "files": files,
            "readonly": [SOURCE_FILENAME, "index.md"],
            "review": {
                "role": "note_review",
                "prompt": "Review",
                "system": "Reviewer",
                "maxRounds": 3,
                "targets": list(NOTE_HEADERS),
                "sources": [SOURCE_FILENAME],
            },
        },
    )
    pipeline._save(state)
    return state


def test_note_log_blocks_drop_message_channel(tmp_path):
    from plugins.notes.view import note_log_blocks

    task = {
        "agents": {
            "main": {
                "id": "main",
                "role": ExecutionRole.WRITER,
                "label": "Writer",
                "status": ExecutionStatus.RUNNING,
                "blocks": [],
            }
        }
    }
    state = {"session_id": "lecture", "tasks": [task], "error": ""}
    channel = note_log_blocks(state)[0]
    assert channel["send_action"] == "notes.message"
    assert channel["send_values"] == {"session_id": "lecture"}
    silent = note_log_blocks(state, message_channel=False)[0]
    assert silent["send_action"] == ""
    assert silent["send_values"] == {}
    assert silent["agents"] == channel["agents"]


def test_continuation_admission_stages(tmp_path):
    from core.events import Event

    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        pipeline = env.pipeline
        with pipeline.condition:
            state = saved_writer(pipeline)
            payload = {
                "session_id": "lecture",
                "agent_session_id": "writer",
                "message": "first\nline",
            }
            assert pipeline.message(payload) == {"ok": True, "refresh": True}
            assert pipeline.message({**payload, "message": "second"})["ok"]
            assert list(pipeline.queue) == [("lecture", NoteTaskKind.FINAL, -1)]
            assert pipeline.writer_messages["lecture"] == ["first\nline", "second"]
            assert (
                pipeline.status("lecture")["generation_state"]
                == GenerationState.GENERATING
            )
            pipeline.queue.clear()
            pipeline.writer_messages.pop("lecture")
            pipeline.continuations["lecture"] = ContinuationStage.STARTING
            assert not pipeline.message(payload)["ok"]
            task = {
                "session_id": "lecture",
                "agents": {
                    "main": pipeline._execution_agent(
                        "main", ExecutionRole.WRITER, "Writer", session_id="writer"
                    ),
                    "review": pipeline._execution_agent(
                        "review", ExecutionRole.REVIEWER, "Review", session_id="child"
                    ),
                },
            }
            pipeline.agent_tasks["writer"] = task
            task["ready"] = True
            pipeline._agent_event(
                Event(AgentEventType.RUN_READY, {"session_id": "writer"}, 0, 0)
            )
            assert pipeline.continuations["lecture"] == ContinuationStage.LIVE
            sent = []
            env.agent.message = lambda target, text: (
                sent.append((target, text)) or {"accepted": True}
            )
            assert pipeline.message(payload) == {
                "ok": True,
                "message": "",
                "refresh": False,
            }
            assert pipeline.message({**payload, "agent_session_id": "child"})["ok"]
            assert sent == [("writer", "first\nline"), ("child", "first\nline")]
            assert not pipeline.message({**payload, "session_id": "other"})["ok"]
            pipeline.continuations["lecture"] = ContinuationStage.FINISHING
            assert not pipeline.message(payload)["ok"]
            pipeline.agent_tasks.clear()
            pipeline.continuations.clear()
            state["phase"] = NotePhase.PUBLISHED
            assert not pipeline.message({**payload, "agent_session_id": "child"})["ok"]
            assert not pipeline.message(
                {**payload, "agent_session_id": "completed-chunk"}
            )["ok"]
            assert pipeline.message(payload)["ok"]
            pipeline.queue.clear()
            pipeline.writer_messages.clear()
            pipeline.continuations.clear()


@pytest.mark.parametrize(
    "review_enabled, review_passed", [(True, False), (True, True), (False, False)]
)
def test_continuation_requires_approval_and_preserves_qa(
    tmp_path, review_enabled, review_passed
):
    from core.note_document import build_block, parse_blocks

    def run(session, instruction):
        write_notes(session, "Revised body")
        return note_result(review_passed=review_passed)

    with note_pipeline(tmp_path, run) as env:
        pipeline = env.pipeline
        with pipeline.condition:
            state = saved_writer(pipeline)
            state["review_passed"] = False
            if not review_enabled:
                state["writer"]["review"] = None
            notes = tmp_path / "sessions" / "lecture" / "notes"
            qa = build_block(
                "qa-saved", "2026-11-17", question="Question", answer="Answer"
            )
            path = notes / "note_knowledge.md"
            path.write_text(path.read_text() + "\n" + qa)
            before = path.read_bytes()
            frozen_source = (
                pipeline._directory("lecture")
                / state["writer"]["files"][SOURCE_FILENAME]
            ).read_bytes()
            reopened = []

            def reopen(session_id, **params):
                assert session_id == "writer"
                assert params["class_id"] == "lecture"
                assert "Latest body" in params["workspace"].text("note_knowledge.md")
                assert "qa:begin" not in params["workspace"].text("note_knowledge.md")
                if review_enabled:
                    assert params["meta"]["review"] == state["writer"]["review"]
                else:
                    assert "review" not in params["meta"]
                session = SimpleNamespace(id=session_id, **params)
                env.agent.sessions[session_id] = session
                reopened.append(session)
                return session

            env.agent.reopen = reopen
            pipeline.active["continuation"] = {"session_id": "lecture"}
            pipeline.continuations["lecture"] = ContinuationStage.STARTING
        pipeline._execute(
            "continuation",
            "lecture",
            NoteTaskKind.FINAL,
            -1,
            [],
            ["first\nline", "second"],
        )
        status = pipeline.status("lecture")
        published = not review_enabled or review_passed
        assert status["phase"] == (
            NotePhase.PUBLISHED if published else NotePhase.FAILED
        )
        assert status["review_passed"] is published
        assert (
            pipeline.status("lecture")["generation_state"] == GenerationState.FINISHED
        )
        assert not pipeline.continuations and not pipeline.writer_messages
        assert len(reopened) == len(env.agent.calls) == 1
        assert env.agent.calls[0][1] == "first\nline"
        assert env.agent.follow_ups == [["second"]]
        if not published:
            assert path.read_bytes() == before
            return
        published = path.read_text()
        assert "Revised body" in published
        preserved = parse_blocks(published)
        expected = parse_blocks(qa)
        assert [
            (block.id, block.question, block.answer, block.status)
            for block in preserved
        ] == [
            (block.id, block.question, block.answer, block.status) for block in expected
        ]
        assert published.index("Revised body") < preserved[0].start
        assert (
            pipeline._directory("lecture") / state["writer"]["files"][SOURCE_FILENAME]
        ).read_bytes() == frozen_source
        assert not env.agent.sessions


def test_failed_continuation_can_retry(tmp_path):
    def run(session, instruction):
        if instruction == "First revision":
            write_notes(session, "Unpublished revision")
            return note_result(error="Continuation generation failed")
        assert instruction == "Retry revision"
        assert "Latest body" in session.workspace.text("note_knowledge.md")
        return write_notes(session, "Recovered revision")

    with note_pipeline(tmp_path, run) as env:
        pipeline = env.pipeline

        def reopen(session_id, **params):
            session = SimpleNamespace(id=session_id, **params)
            env.agent.sessions[session_id] = session
            return session

        env.agent.reopen = reopen
        with pipeline.condition:
            state = saved_writer(pipeline)
            state["writer"]["review"] = None
            notes = tmp_path / "sessions" / "lecture" / "notes"
            published = {name: (notes / name).read_bytes() for name in NOTE_HEADERS}
            payload = {
                "session_id": "lecture",
                "agent_session_id": "writer",
                "message": "First revision",
            }
            assert pipeline.message(payload)["ok"]
            assert pipeline.condition.wait_for(
                lambda: state["phase"] == NotePhase.FAILED and not pipeline.active,
                timeout=8,
            )
            status = pipeline.status("lecture")
            assert status["error"] == "Continuation generation failed"
            assert status["generation_state"] == GenerationState.FINISHED
            assert not state["finalize_requested"]
            assert not pipeline.continuations and not pipeline.writer_messages
            assert {
                name: (notes / name).read_bytes() for name in NOTE_HEADERS
            } == published
            assert pipeline.message({**payload, "message": "Retry revision"})["ok"]
            assert pipeline.condition.wait_for(
                lambda: state["phase"] == NotePhase.PUBLISHED and not pipeline.active,
                timeout=8,
            )
            assert any(
                row["error"] == "Continuation generation failed"
                for row in pipeline.status("lecture")["errors"]
            )
        assert [instruction for _, instruction in env.agent.calls] == [
            "First revision",
            "Retry revision",
        ]
        assert all(
            "Recovered revision" in (notes / name).read_text() for name in NOTE_HEADERS
        )
        assert not env.agent.sessions


@pytest.mark.parametrize("draft", [False, True])
def test_initial_failure_cannot_continue(tmp_path, draft):
    def run(session, instruction):
        write_notes(session, "Unpublished initial notes")
        if draft:
            env.pipeline._publish_lecture(
                lecture_of(session), session.workspace, draft=True
            )
        return note_result(error="Initial generation failed")

    with note_pipeline(tmp_path, run, settings={"notes.chunks_enabled": False}) as env:
        pipeline = env.pipeline
        session = env.hub.start_session("cancelled-review")
        session.transcript.append("Definition", start=0, end=10)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        with pipeline.condition:
            assert pipeline.finalize(session.session_id)
            state = pipeline._state(session.session_id)
            assert pipeline.condition.wait_for(
                lambda: state["phase"] == NotePhase.FAILED and not pipeline.active,
                timeout=8,
            )
            writer_id = state["writer"]["session_id"]
            assert state["finalize_requested"]
            assert not pipeline.message(
                {
                    "session_id": session.session_id,
                    "agent_session_id": writer_id,
                    "message": "Continue",
                }
            )["ok"]
            assert (
                pipeline.status(session.session_id)["error"]
                == "Initial generation failed"
            )
            assert not pipeline.queue and not pipeline.continuations
        notes = tmp_path / "sessions" / session.session_id / "notes"
        assert all((notes / name).exists() == draft for name in NOTE_HEADERS)
        assert len(env.agent.calls) == 1


@pytest.mark.parametrize("review_enabled", [False, True])
def test_continuation_starts_fresh_after_restart(tmp_path, review_enabled):
    import json

    from core.note_document import build_block, parse_blocks

    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        with env.pipeline.condition:
            state = saved_writer(env.pipeline)
            if not review_enabled:
                state["writer"]["review"] = None
            env.pipeline._save(state)
        original = dict(state["writer"])
        notes = tmp_path / "sessions" / "lecture" / "notes"
        qa = build_block("qa-saved", "2026-11-17", question="Question", answer="Answer")
        path = notes / "note_knowledge.md"
        path.write_text(path.read_text() + "\n" + qa)
        source = env.pipeline._directory("lecture") / original["files"][SOURCE_FILENAME]
        frozen = source.read_bytes()

    def run(session, instruction):
        assert instruction == "Revise the notes"
        assert session.id != original["session_id"]
        assert session.role == "note_writer"
        assert session.system_prompt == original["system_prompt"]
        assert session.tools == original["tools"]
        assert session.meta == (
            {"review": original["review"]} if review_enabled else {}
        )
        for name in NOTE_HEADERS:
            assert "Latest body" in session.workspace.text(name)
            assert "qa:begin" not in session.workspace.text(name)
        assert session.workspace.path(SOURCE_FILENAME) == source
        with pytest.raises(PermissionError):
            session.workspace.write(SOURCE_FILENAME, "Changed source")
        write_notes(session, "Revised after restart")
        return note_result(review_passed=review_enabled)

    with note_pipeline(tmp_path, run) as env:
        pipeline = env.pipeline
        env.agent.can_resume = lambda session_id: (False, "transcript unavailable")
        with pipeline.condition:
            assert pipeline.message(
                {
                    "session_id": "lecture",
                    "agent_session_id": original["session_id"],
                    "message": "Revise the notes",
                }
            )["ok"]
            assert pipeline.message(
                {
                    "session_id": "lecture",
                    "agent_session_id": original["session_id"],
                    "message": "Keep the examples",
                }
            )["ok"]
            state = pipeline._state("lecture")
            assert pipeline.condition.wait_for(
                lambda: (
                    state["phase"] in (NotePhase.PUBLISHED, NotePhase.FAILED)
                    and not pipeline.active
                ),
                timeout=8,
            )
            assert state["phase"] == NotePhase.PUBLISHED, state["error"]
        assert len(env.agent.calls) == 1
        assert env.agent.follow_ups == [["Keep the examples"]]
        writer_id = env.agent.calls[0][0].id
        assert state["writer"]["session_id"] == writer_id
        saved = json.loads((pipeline._directory("lecture") / "state.json").read_text())
        assert saved["writer"]["session_id"] == writer_id
        assert all(
            "Revised after restart" in (notes / name).read_text()
            for name in NOTE_HEADERS
        )
        blocks = parse_blocks(path.read_text())
        assert [
            (block.id, block.question, block.answer, block.status) for block in blocks
        ] == [("qa-saved", "Question", "Answer", "pending")]
        assert source.read_bytes() == frozen


def test_stop_discards_queued_continuation(tmp_path):
    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        pipeline = env.pipeline
        with pipeline.condition:
            saved_writer(pipeline)
            payload = {
                "session_id": "lecture",
                "agent_session_id": "writer",
                "message": "Continue",
            }
            assert pipeline.message(payload)["ok"]
            assert pipeline.stop("lecture")
            assert not pipeline.queue and not pipeline.writer_messages
            assert not pipeline.continuations
            assert not pipeline.message(payload)["ok"]
            assert pipeline.status("lecture")["phase"] == NotePhase.CANCELLED


def test_restored_writer_is_selectable(tmp_path):
    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        with env.pipeline.condition:
            saved_writer(env.pipeline)
    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        state = env.pipeline.status("lecture")
        assert state["phase"] == NotePhase.PUBLISHED
        assert state["tasks"][0]["agents"]["main"]["session_id"] == "writer"
        assert (
            state["tasks"][0]["agents"]["main"]["status"] == ExecutionStatus.COMPLETED
        )


def test_coordinator_claims_one_continuation_batch(tmp_path):
    started = threading.Event()
    release = threading.Event()
    claimed = []
    with note_pipeline(
        tmp_path, lambda session, instruction: note_result(), releases=(release,)
    ) as env:
        pipeline = env.pipeline

        def execute(token, sid, kind, index, records, messages=None):
            claimed.append((sid, kind, messages))
            started.set()
            assert release.wait(8)
            with pipeline.condition:
                pipeline.active.pop(token)
                pipeline.continuations.pop(sid)
                state = pipeline._state(sid)
                state.update(phase=NotePhase.PUBLISHED, finalize_requested=False)
                pipeline.condition.notify_all()
            pipeline.ctx.ui.refresh("released")

        pipeline._execute = execute
        with pipeline.condition:
            saved_writer(pipeline)
            payload = {
                "session_id": "lecture",
                "agent_session_id": "writer",
                "message": "first",
            }
            assert pipeline.message(payload)["ok"]
            assert pipeline.message({**payload, "message": "second"})["ok"]
        assert started.wait(3)
        assert claimed == [("lecture", NoteTaskKind.FINAL, ["first", "second"])]
        assert not pipeline.message({**payload, "message": "while starting"})["ok"]
        release.set()
        env.wait_until(lambda: not pipeline.active)
        assert not pipeline.queue and not pipeline.writer_messages


def test_stale_review_does_not_show_passed(tmp_path):
    import json
    from core.events import Event

    with note_pipeline(tmp_path, lambda session, instruction: note_result()) as env:
        with env.pipeline.condition:
            saved_writer(env.pipeline)
            task = {"session_id": "lecture", "agents": {}, "label": "Writer"}
            env.pipeline.agent_tasks["writer"] = task
            content = json.dumps(
                {
                    "correct": True,
                    "findings": [],
                    "explanation": "Snapshot",
                }
            )
            env.pipeline._agent_event(
                Event(
                    AgentEventType.REVIEWER,
                    {
                        "session_id": "writer",
                        "reviewer_id": "review-child",
                        "role": "note_review",
                        "finished": True,
                        "round": 1,
                        "stale": True,
                        "content": content,
                    },
                    0,
                    0,
                )
            )
            child = task["agents"]["review-child"]
            assert child["session_id"] == "review-child"
            assert child["review_passed"] is False
            env.pipeline.agent_tasks.clear()


@pytest.mark.parametrize("phase", [NotePhase.CANCELLED, NotePhase.FAILED])
def test_incomplete_notes_restart_on_explicit_start(tmp_path, phase):
    def run(session, instruction):
        return write_notes(session, "Resumed note")

    with note_pipeline(tmp_path, run, settings={"notes.chunks_enabled": False}) as env:
        session = env.hub.start_session("resume-notes")
        session.transcript.append("Resumed theorem", start=0, end=2)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 2, final=True)

        state = env.pipeline._state(session.session_id)
        state["phase"] = phase
        state["restart_cancelled"] = phase == NotePhase.CANCELLED

        assert env.pipeline.start(session.session_id)
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        source = env.pipeline.source_path(session.session_id).read_text()
        assert "Resumed theorem" in source
        assert not env.pipeline.start(session.session_id)


def test_supplement_preserves_successful_chunks(tmp_path):
    counts = {"First step": 0, "Second step": 0}

    def run(session, _instruction):
        if "source.md" not in session.workspace:
            return write_notes(session, "Complete notes")
        source = session.workspace.text("source.md")
        step = "First step" if "First step" in source else "Second step"
        counts[step] += 1
        if step == "Second step" and counts[step] == 1:
            return note_result(error="Interrupted")
        assert "课外补充范围：仅课堂内容" in session.system_prompt
        return write_notes(session, step)

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.supplement_level": "full", "notes.overlap_seconds": 0},
    ) as env:
        session = env.hub.start_session("retry-chunks")
        session.transcript.append("First step", start=0, end=10)
        session.transcript.append("Second step", start=10, end=20)
        env.hub.end_session()
        sid = session.session_id
        env.hub.seal_text(sid, StreamKind.TRANSCRIPT, 20, final=True)
        env.wait_until(
            lambda: (
                env.pipeline.status(sid)["generation_state"] == GenerationState.FINISHED
            )
        )
        assert env.pipeline.status(sid)["failed_chunks"] == 1
        assert env.pipeline.start(sid)
        env.wait_until(lambda: env.pipeline.status(sid)["phase"] == NotePhase.PUBLISHED)
        assert counts == {"First step": 1, "Second step": 2}
        assert not env.pipeline.status(sid)["errors"]


def test_same_id_reprocess_replaces_notes(tmp_path):
    def run(session, instruction):
        return write_notes(session, session.workspace.text(SOURCE_FILENAME))

    with note_pipeline(tmp_path, run, settings={"notes.chunks_enabled": False}) as env:
        old = env.hub.start_session("same-class")
        old.transcript.append("Old unique theorem", start=0, end=2)
        env.hub.end_session()
        env.hub.seal_text(old.session_id, StreamKind.TRANSCRIPT, 2, final=True)
        assert env.pipeline.start(old.session_id)
        env.wait_until(
            lambda: env.pipeline.status(old.session_id)["phase"] == NotePhase.PUBLISHED
        )
        assert env.pipeline.reset(old.session_id)
        root = tmp_path / "sessions" / old.session_id
        assert not (root / "notes").exists()
        assert not (root / "note_work").exists()
        assert not (root / SOURCE_FILENAME).exists()
        assert not env.pipeline.writer_messages
        assert not env.pipeline.continuations

        session = env.hub.start_session(old.session_id)
        assert env.pipeline.status(session.session_id)["total_chunks"] == 0
        session.transcript.append("Fresh unique theorem", start=0, end=1)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 1, final=True)
        assert env.pipeline.start(session.session_id)
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        source = env.pipeline.source_path(session.session_id).read_text()
        assert "Fresh unique theorem" in source
        assert "Old unique theorem" not in source
        for filename, _ in env.pipeline.note_files(NotePublication.FINAL).values():
            text = (root / "notes" / filename).read_text()
            assert "Fresh unique theorem" in text
            assert "Old unique theorem" not in text


@pytest.mark.parametrize("failure", ["write", "review"])
def test_same_id_fill_keeps_published_notes_until_reviewed_update(tmp_path, failure):
    import json

    from core.coverage import CoverageStore
    from core.media import MediaKind
    from core.note_document import build_block, parse_blocks
    from plugins.notes.view import NotesView

    sid = "fill-class"
    root = tmp_path / "sessions" / sid
    root.mkdir(parents=True)
    transcript = root / "transcript.jsonl"
    transcript.write_text('{"start": 0, "end": 2, "text": "Valid theorem"}\n')
    visual = root / "visual.jsonl"
    failed_window = {
        "start": 2,
        "end": 4,
        "error": {"code": "thinking_loop", "message": "Repeated board", "attempts": 3},
    }
    visual.write_text(json.dumps(failed_window) + "\n")
    attempts = []

    def run(session, instruction):
        source = session.workspace.text(SOURCE_FILENAME)
        attempts.append(source)
        assert "Valid theorem" in source
        if len(attempts) == 1:
            assert "Repeated board" in source
            write_notes(session, "Published note")
            return note_result(review_passed=True)
        assert "Repaired board" in source
        assert "Repeated board" not in source
        assert "request_review" in instruction
        if len(attempts) == 2:
            write_notes(session, "Rejected change")
            env.pipeline._publish_lecture(sid, session.workspace, draft=True)
            return note_result(error="Write failed" if failure == "write" else None)
        write_notes(session, "Updated note")
        return note_result(review_passed=True)

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.chunks_enabled": False, "notes.review_enabled": True},
    ) as env:
        pipeline = env.pipeline
        view = NotesView()
        view.pipeline = pipeline
        view.ctx = pipeline.ctx
        assert pipeline.start(sid)
        env.wait_until(
            lambda: (
                pipeline.status(sid)["phase"] == NotePhase.PUBLISHED
                and pipeline.status(sid)["generation_state"] == GenerationState.FINISHED
            )
        )
        note = root / "notes" / "note_knowledge.md"
        qa = build_block("qa-old", "2026-11-17", question="Question", answer="Answer")
        note.write_text(note.read_text() + "\n" + qa)
        before = note.read_bytes()
        old_source = pipeline.source_path(sid).read_bytes()
        fill_meta = {"fill_for": sid}

        def stop_fill():
            env.hub.end_session()
            env.hub.seal_text(sid, StreamKind.TRANSCRIPT, 8, final=True)
            view._stopped({"session_id": sid, "meta": fill_meta})
            with pipeline.condition:
                pipeline._schedule(sid)
                assert not pipeline.queue and not pipeline.active

        env.hub.start_session(sid, meta=fill_meta)
        stop_fill()
        assert not pipeline.status(sid)["can_update"]
        assert not pipeline.update(sid)
        assert len(attempts) == 1

        visual.write_text(json.dumps({**failed_window, "start": 6, "end": 8}) + "\n")
        env.hub.start_session(sid, meta=fill_meta)
        with visual.open("a") as handle:
            handle.write('{"start": 6, "end": 8, "text": "Repaired board"}\n')
        CoverageStore(tmp_path, sid).mark(MediaKind.VIDEO, 6, 8)
        assert not pipeline.status(sid)["can_update"]
        stop_fill()
        assert pipeline.status(sid)["can_update"]
        assert not pipeline.status(sid)["errors"]
        assert len(attempts) == 1
        assert pipeline.update(sid)
        env.wait_until(lambda: pipeline.status(sid)["can_update"])
        status = pipeline.status(sid)
        assert status["phase"] == NotePhase.FAILED
        assert status["review_passed"]
        assert note.read_bytes() == before
        assert pipeline.source_path(sid).read_bytes() == old_source
        assert not pipeline.finalize(sid)
        assert pipeline.update(sid)
        env.wait_until(lambda: pipeline.status(sid)["phase"] == NotePhase.PUBLISHED)
        assert not pipeline.status(sid)["can_update"]
        assert not pipeline.update(sid)
        assert len(attempts) == 3
        published = note.read_text()
        assert "Updated note" in published and "Rejected change" not in published
        assert [block.id for block in parse_blocks(published)] == ["qa-old"]
        assert qa.strip() in published
        assert "Repaired board" in pipeline.source_path(sid).read_text()


def test_previous_classes_use_course_identity_and_scheduled_time(tmp_path):
    import json
    import os

    from core.note_document import build_block

    root = tmp_path / "sessions"
    target = "course-1-20261120-0900"
    facts = "Current source only"
    qa = build_block(
        "qa-history", "2026-11-17", question="Private question", answer="Private answer"
    )

    def save(sid, body, *, course_id="course-1", begin=None, published=True, mtime=1):
        directory = root / sid
        work = directory / "note_work"
        work.mkdir(parents=True)
        meta = {"course_name": "Same displayed name", "course_id": course_id}
        if begin:
            meta["class_begin"] = begin
        (directory / "meta.json").write_text(
            json.dumps({"meta": meta, "started_at": mtime})
        )
        (work / "state.json").write_text(
            json.dumps(
                {
                    "session_id": sid,
                    "chunks": [],
                    "published_end": 0,
                    "phase": NotePhase.PUBLISHED if published else NotePhase.WRITING,
                    "error": "",
                }
            )
        )
        notes = directory / "notes"
        notes.mkdir()
        note = notes / "note_knowledge.md"
        note.write_text("# Notes\n\n" + body + "\n\n## 问答\n\n" + qa)
        os.utime(note, (mtime, mtime))

    save("course-1-20261110-0900", "First class notation", mtime=10)
    save("scheduled-class", "Second class notation", begin="2026-11-17 09:00:00")
    save("course-1-20261125-0900", "Future class")
    save("same-start", "Same class time", begin="2026-11-20 09:00:00")
    save("no-class-time", "Unknown class time")
    save("course-10-20261112-0900", "Other course", course_id="course-10")
    save("no-course-id", "Unidentified course", course_id="")
    save("course-1-20261113-0900", "Unpublished draft", published=False)
    save(target, "Current draft", published=False)
    (root / target / "transcript.jsonl").write_text(json.dumps({"text": facts}) + "\n")

    def run(session, instruction):
        name = "previous_notes.md"
        assert name in session.workspace.readonly
        history = session.workspace.text(name)
        assert history.index("First class notation") < history.index(
            "Second class notation"
        )
        for excluded in (
            "Future class",
            "Same class time",
            "Unknown class time",
            "Other course",
            "Unidentified course",
            "Unpublished draft",
            "Current draft",
            "Private question",
            "Private answer",
        ):
            assert excluded not in history
        assert facts in session.workspace.text(SOURCE_FILENAME)
        assert "First class notation" not in session.workspace.text(SOURCE_FILENAME)
        assert session.meta["review"]["sources"] == [SOURCE_FILENAME]
        assert "不得用较早课次的完整笔记证明本次课次讲过某项内容" in instruction
        write_notes(session, "Current class")
        return note_result(review_passed=True)

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.chunks_enabled": False, "notes.review_enabled": True},
    ) as env:
        assert env.pipeline.start(target)
        env.wait_until(
            lambda: env.pipeline.status(target)["phase"] == NotePhase.PUBLISHED
        )


def test_reset_drains_running_writer(tmp_path):
    started = threading.Event()
    release = threading.Event()
    reset_done = threading.Event()

    def run(session, instruction):
        started.set()
        assert release.wait(8)
        return write_notes(session, "Cancelled output")

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.chunks_enabled": False},
        releases=(release,),
    ) as env:
        session = env.hub.start_session("reset-writer")
        session.transcript.append("Theorem", start=0, end=2)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 2, final=True)
        assert env.pipeline.start(session.session_id)
        assert started.wait(8)

        def reset():
            env.pipeline.reset(session.session_id)
            reset_done.set()

        worker = threading.Thread(target=reset)
        worker.start()
        try:
            with env.pipeline.condition:
                assert env.pipeline.condition.wait_for(
                    lambda: env.pipeline._state(session.session_id).get(
                        "restart_cancelled"
                    ),
                    timeout=8,
                )
            assert not reset_done.is_set()
            release.set()
            assert reset_done.wait(8)
            root = tmp_path / "sessions" / session.session_id
            assert not (root / "notes").exists()
            assert not (root / "note_work").exists()
            assert not env.pipeline.active
        finally:
            release.set()
            worker.join(8)


def test_empty_selection_does_not_create_note_state(tmp_path):
    with note_pipeline(tmp_path, lambda *args: note_result()) as env:
        for processing in (False, True):
            if processing:
                env.hub.start_session("processing")
            with env.pipeline.condition:
                sessions = set(env.pipeline.sessions)
                status = env.pipeline.status()
                assert status["session_id"] == ""
                assert status["generation_state"] == GenerationState.NOT_STARTED
                assert status["tasks"] == []
                for target in (None, "", "boot"):
                    for action in ("start", "finalize", "stop", "reset", "delete"):
                        assert not getattr(env.pipeline, action)(target)
                    assert env.pipeline.draft_paths(target) == {}
                    assert env.pipeline.source_path(target) is None
                assert set(env.pipeline.sessions) == sessions
        assert not (tmp_path / "sessions" / "note_work").exists()
        assert not (tmp_path / "sessions" / "notes").exists()
        assert not (tmp_path / "sessions" / "boot").exists()


def test_selected_status_does_not_follow_processing(tmp_path, navigation):
    writer_started = threading.Event()
    release_writer = threading.Event()

    def run(session, instruction):
        writer_started.set()
        assert release_writer.wait(8)
        return write_notes(session, "Background source")

    with note_pipeline(
        tmp_path,
        run,
        settings={"notes.chunks_enabled": False},
        releases=(release_writer,),
    ) as env:
        session = env.hub.start_session("processing")
        session.transcript.append("Background source", start=0, end=10)
        env.hub.end_session()
        env.hub.seal_text(session.session_id, StreamKind.TRANSCRIPT, 10, final=True)
        assert env.pipeline.start(session.session_id)
        assert writer_started.wait(8)
        navigation.class_id = "unprocessed"
        status = env.pipeline.status()
        assert status["session_id"] == "unprocessed"
        assert status["generation_state"] == GenerationState.NOT_STARTED
        assert status["tasks"] == []
        assert status["published_end"] == 0
        assert env.pipeline.status(session.session_id)["generation_state"] == (
            GenerationState.GENERATING
        )
        for target in ("", "boot"):
            assert not env.pipeline.finalize(target)
            assert not env.pipeline.stop(target)
            assert env.pipeline.status(target)["session_id"] == ""
        navigation.class_id = ""
        assert env.pipeline.status()["session_id"] == ""
        assert env.pipeline.source_path() is None
        release_writer.set()
        env.wait_until(
            lambda: (
                env.pipeline.status(session.session_id)["phase"] == NotePhase.PUBLISHED
            )
        )
        source = env.pipeline.source_path(session.session_id).read_text()
        assert "Background source" in source
        assert navigation.class_id == ""


def test_startup_loads_class_state_without_boot(tmp_path):
    import json

    for sid in ("boot", "real-course"):
        root = tmp_path / "sessions" / sid / "note_work"
        root.mkdir(parents=True)
        (root / "state.json").write_text(
            json.dumps(
                {
                    "session_id": sid,
                    "source_digest": "",
                    "chunks": [],
                    "published_end": 12.0,
                    "finalize_requested": False,
                    "phase": NotePhase.PUBLISHED,
                    "error": "",
                }
            )
        )
    with note_pipeline(tmp_path, lambda *args: note_result()) as env:
        assert set(env.pipeline.sessions) == {"real-course"}
        status = env.pipeline.status("real-course")
        assert status["phase"] == NotePhase.PUBLISHED
        assert status["published_end"] == 12
        assert env.pipeline.status()["session_id"] == ""


@pytest.mark.parametrize("published", [False, True])
def test_startup_leaves_saved_note_work_idle(tmp_path, published):
    import json

    sid = "saved-pending-work"
    root = tmp_path / "sessions" / sid
    work = root / "note_work"
    work.mkdir(parents=True)
    (root / "transcript.jsonl").write_text(
        '{"start": 0, "end": 2, "text": "Saved source"}\n'
    )
    (work / "state.json").write_text(
        json.dumps(
            {
                "session_id": sid,
                "published_digest": "old-publication" if published else "",
                "chunks": [
                    {"index": 0, "state": ChunkState.PENDING},
                    {"index": 1, "state": ChunkState.RUNNING},
                ],
                "published_end": 0,
                "finalize_requested": True,
                "phase": NotePhase.WRITING if published else NotePhase.CHUNKING,
                "error": "",
            }
        )
    )
    with note_pipeline(
        tmp_path, lambda *_: pytest.fail("Unexpected startup run")
    ) as env:
        pipeline = env.pipeline
        with pipeline.condition:
            status = pipeline.status(sid)
            assert status["generation_state"] == GenerationState.FINISHED
            assert status["phase"] == NotePhase.CANCELLED
            assert status["pending_chunks"] == status["running_chunks"] == 0
            assert status["can_update"] is published
            assert not pipeline.finalize(sid)
            pipeline._schedule(sid)
            assert not pipeline.queue and not pipeline.active
        assert not env.agent.calls
