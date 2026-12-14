import json
from types import SimpleNamespace

import pytest

from core.context import require_user_id, user_context
from core.scheduler import GroupChannel, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.ask.plugin import AskPlugin
from plugins.reader import ReaderPlugin
from tests.support import FakeLLM, FakeSettings, plugin_context
from tests.test_reader import publish


class AnswerAgent:
    def __init__(self):
        self.sessions = []
        self.prompts = []
        self.closed = []
        self.inputs = []
        self.results = []

    def create_session(self, **kwargs):
        session = SimpleNamespace(id=f"answer-{len(self.sessions)}", **kwargs)
        self.sessions.append(session)
        return session

    def run(self, session_id, prompt):
        self.prompts.append(prompt)
        session = next(session for session in self.sessions if session.id == session_id)
        self.inputs.append(
            {name: session.workspace.text(name) for name in session.workspace.readonly}
        )
        result = SimpleNamespace(error=None, final_message="Answer")
        self.results.append(result)
        return result

    def close(self, session_id):
        self.closed.append(session_id)

    def cancel(self, session_id):
        pass


@pytest.fixture
def ask_env(tmp_path):
    with user_context("ask-user"):
        yield from _ask_env(tmp_path)


def _ask_env(tmp_path):
    settings, agent, llm = FakeSettings(), AnswerAgent(), FakeLLM()
    reader = ReaderPlugin()
    reader_ctx = plugin_context(tmp_path, "reader")
    reader.setup(reader_ctx)
    ctx = plugin_context(
        tmp_path,
        "ask",
        services={
            "settings": settings,
            "agent": agent,
            "reader": reader_ctx.require("reader"),
        },
        llm=llm,
    )
    plugin = AskPlugin()
    plugin.setup(ctx)
    note = publish(
        tmp_path,
        "note_knowledge.md",
        "# Lecture\nFull document outside the selection\nselected text\n",
    )
    ctx.scheduler.create_phase("lecture", "note", ())
    ctx.scheduler.cancel_phase("lecture", "note")
    try:
        yield plugin, ctx, agent, settings, note
    finally:
        plugin.teardown()
        reader.teardown()


def run_answers(plugin, ctx, tmp_path):
    for group in plugin._groups("lecture"):
        (step,) = group.steps
        with StepWorkspace(tmp_path, "lecture", "ask", step.id) as workspace:
            step.runner(
                StepContext(
                    workspace.user_id,
                    workspace.scope,
                    "ask",
                    step.id,
                    group.id,
                    workspace,
                    GroupChannel(),
                    CancellationEvent(),
                )
            )


@pytest.mark.parametrize("intensity", ["instant", "research"])
def test_ask_persists_separate_answer_and_fold(ask_env, tmp_path, intensity):
    plugin, ctx, agent, _, note = ask_env
    original = note.read_bytes()
    result = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "anchor_quote": "selected text",
            "question": "Why?",
            "intensity": intensity,
        },
    )
    run_answers(plugin, ctx, tmp_path)
    items = json.loads(plugin._qa_path("lecture").read_text())
    (item,) = items
    assert item["id"] == result["data"]["id"]
    assert item["answer"] == agent.results[0].final_message
    assert item["status"] == "done"
    assert item["collapsed"] is True
    assert agent.closed == [agent.sessions[0].id]
    if intensity == "research":
        workspace = agent.sessions[0].workspace
        assert agent.inputs[0]["document.md"].encode() == original
        assert "note/note_knowledge.md" in workspace.readonly
    else:
        assert agent.inputs[0] == {}
        assert agent.sessions[0].agent.tools == []
    ctx.require("ask").toggle_collapse("lecture", item["id"], False)
    assert json.loads(plugin._qa_path("lecture").read_text())[0]["collapsed"] is False
    assert note.read_bytes() == original


def test_delete_question_removes_descendants_only(ask_env):
    plugin, ctx, _, _, _ = ask_env

    def ask(question, parent=None):
        return ctx.require("ask").ask(
            "lecture",
            {
                "target_path": "note_knowledge.md",
                "question": question,
                "parent_qa_id": parent,
            },
        )["data"]["id"]

    parent = ask("Parent")
    child = ask("Child", parent)
    ask("Grandchild", child)
    sibling = ask("Sibling")
    ctx.require("ask").delete_qa("lecture", parent)
    assert [
        item["id"] for item in json.loads(plugin._qa_path("lecture").read_text())
    ] == [sibling]


@pytest.mark.parametrize(
    "payload",
    [
        {"question": ""},
        {"question": "Why", "target_path": "missing.md"},
        {
            "question": "Why",
            "target_path": "note_knowledge.md",
            "parent_qa_id": "missing",
        },
    ],
)
def test_ask_rejects_invalid_target_or_question(ask_env, payload):
    _, ctx, agent, _, _ = ask_env
    with pytest.raises(ValueError):
        ctx.require("ask").ask("lecture", payload)
    assert agent.sessions == []


def test_full_anchor_is_saved_independently_of_selection_limit(ask_env, tmp_path):
    plugin, ctx, agent, settings, _ = ask_env
    settings.set("ask.selection_chars", 4)
    quote = "selected text that must remain an exact anchor"
    result = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "anchor_quote": quote,
            "question": "Why?",
        },
    )
    assert result["data"]["anchor_quote"] == quote
    run_answers(plugin, ctx, tmp_path)
    stored = plugin._read(plugin._qa_path("lecture"))
    assert stored[0]["anchor_quote"] == quote
    assert stored[0]["status"] == "done"
    assert len(agent.sessions) == 1


def test_followup_keeps_parent_relation_with_unrelated_latest_answer(ask_env, tmp_path):
    plugin, ctx, agent, settings, _ = ask_env
    settings.set("ask.history_chars", 100)
    parent = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "Parent question",
        },
    )["data"]["id"]
    plugin.update_qa("lecture", parent, answer="Essential parent answer", status="done")
    unrelated = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "Unrelated",
        },
    )["data"]["id"]
    plugin.update_qa("lecture", unrelated, answer="Unrelated text" * 100, status="done")
    child = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "parent_qa_id": parent,
            "question": "Explain that",
        },
    )["data"]["id"]
    run_answers(plugin, ctx, tmp_path)
    items = {item["id"]: item for item in plugin._read(plugin._qa_path("lecture"))}
    assert items[child]["parent_qa_id"] == parent
    assert items[child]["status"] == "done"
    assert len(agent.sessions) == 1


def test_question_dag_is_fixed_and_parent_ordered(ask_env):
    plugin, ctx, _, _, _ = ask_env
    first = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "Parent",
        },
    )["data"]["id"]
    original = next(p for p in ctx.scheduler.snapshot().phases if p.phase == "ask")
    child = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "Child",
            "parent_qa_id": first,
        },
    )["data"]["id"]
    unchanged = next(p for p in ctx.scheduler.snapshot().phases if p.phase == "ask")
    assert unchanged == original
    groups = {group.id: group for group in plugin._groups("lecture")}
    assert groups[f"ask_{child}"].depends_on == (f"ask_{first}",)
    assert groups[f"ask_{first}"].steps[0].quota_fn(None) == {"llm": 1}
    restored = plugin._groups("lecture", original)
    assert [group.id for group in restored] == [f"ask_{first}"]


def test_concurrent_answers_preserve_other_answers_and_new_questions(
    ask_env, tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    plugin, ctx, agent, _, _ = ask_env

    def ask(question):
        return ctx.require("ask").ask(
            "lecture",
            {
                "target_path": "note_knowledge.md",
                "question": question,
            },
        )["data"]["id"]

    first, second = ask("One"), ask("Two")
    barrier = Barrier(2)

    def run(session_id, prompt):
        barrier.wait(timeout=2)
        plugin.update_qa("lecture", first, collapsed=False)
        session = next(
            session for session in agent.sessions if session.id == session_id
        )
        return SimpleNamespace(error=None, final_message=session.name)

    monkeypatch.setattr(agent, "run", run)
    groups = plugin._groups("lecture")
    third = ask("Three")

    @user_context(require_user_id())
    def execute(group):
        (step,) = group.steps
        with StepWorkspace(tmp_path, "lecture", "ask", step.id) as workspace:
            step.runner(
                StepContext(
                    workspace.user_id,
                    workspace.scope,
                    "ask",
                    step.id,
                    group.id,
                    workspace,
                    GroupChannel(),
                    CancellationEvent(),
                )
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(execute, groups))
    items = {item["id"]: item for item in plugin._read(plugin._qa_path("lecture"))}
    assert items[first]["answer"] == f"ask-{first}"
    assert items[second]["answer"] == f"ask-{second}"
    assert items[third]["status"] == "pending"


def test_cancelled_question_does_not_replace_completed_answer(
    ask_env, tmp_path, monkeypatch
):
    plugin, ctx, agent, _, _ = ask_env

    def ask(question):
        return ctx.require("ask").ask(
            "lecture", {"target_path": "note_knowledge.md", "question": question}
        )["data"]["id"]

    first, second = ask("Done"), ask("Cancel")
    preserved = "Preserved answer"
    plugin.update_qa("lecture", first, answer=preserved, status="done")
    cancel = CancellationEvent()

    def run(session_id, prompt):
        cancel.set()
        return SimpleNamespace(error=None, final_message="Discarded answer")

    monkeypatch.setattr(agent, "run", run)
    (group,) = plugin._groups("lecture")
    (step,) = group.steps
    with StepWorkspace(tmp_path, "lecture", "ask", step.id) as workspace:
        step.runner(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "ask",
                step.id,
                group.id,
                workspace,
                GroupChannel(),
                cancel,
            )
        )
    items = {item["id"]: item for item in plugin._read(plugin._qa_path("lecture"))}
    assert items[first]["answer"] == preserved
    assert items[second]["status"] == "pending"
    assert items[second]["answer"] == ""


def test_completed_batch_schedules_only_new_pending_questions(ask_env, tmp_path):
    from core.scheduler import TaskState

    plugin, ctx, _, _, _ = ask_env
    first = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "First batch",
        },
    )["data"]["id"]
    next_question = ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "note_knowledge.md",
            "question": "Next batch",
        },
    )["data"]["id"]
    phase = next(p for p in ctx.scheduler.snapshot().phases if p.phase == "ask")
    for group in plugin._groups("lecture", phase):
        (step,) = group.steps
        with StepWorkspace(tmp_path, "lecture", "ask", step.id) as workspace:
            step.runner(
                StepContext(
                    workspace.user_id,
                    workspace.scope,
                    "ask",
                    step.id,
                    group.id,
                    workspace,
                    GroupChannel(),
                    CancellationEvent(),
                )
            )
    assert (
        next(
            item
            for item in plugin._read(plugin._qa_path("lecture"))
            if item["id"] == first
        )["status"]
        == "done"
    )
    ctx.scheduler.cancel_phase("lecture", "ask")
    completed = next(
        p for p in ctx.scheduler.snapshot().phases if p.phase == "ask"
    ).model_dump()
    completed["state"] = TaskState.COMPLETED
    completed["meta"] = {}
    plugin._on_scheduler({"state": {"phases": [completed]}})
    scheduled = next(p for p in ctx.scheduler.snapshot().phases if p.phase == "ask")
    assert [group.id for group in scheduled.groups] == [f"ask_{next_question}"]


def test_chunk_question_depends_on_its_prepare_source_not_final_notes(
    ask_env, tmp_path
):
    _, ctx, _, _, _ = ask_env
    publish(tmp_path, "chunks/0000/note_knowledge.md", "Chunk proof", phase="prepare")
    ctx.scheduler.create_phase("lecture", "prepare", ())
    ctx.scheduler.cancel_phase("lecture", "prepare")
    ctx.require("ask").ask(
        "lecture",
        {
            "target_path": "chunks/0000/note_knowledge.md",
            "question": "Explain this chunk",
        },
    )
    phase = next(p for p in ctx.scheduler.snapshot().phases if p.phase == "ask")
    assert [(d.key.phase, d.mode) for d in phase.depends_on] == [("prepare", "hard")]
