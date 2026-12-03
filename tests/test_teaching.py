from __future__ import annotations

import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from bs4 import BeautifulSoup

from config import load_config
from core.agent_types import (
    AgentEventType,
    ExecutionBlockKind,
    ExecutionBlockStatus,
    ExecutionStatus,
    IpcMethod,
)
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from core.ui import BlockType
from plugins.agent import AgentPlugin
from plugins.conversation import ConversationPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from plugins.teaching import TeachingPlugin
from test_agent import ScriptedRuntime, StubLLMPlugin


class TeachingRuntime(ScriptedRuntime):
    def __init__(self, script):
        super().__init__(script)
        self.steering = None

    def call(self, method, **params):
        if method == IpcMethod.MESSAGE and self.steering is not None:
            return {"accepted": self.steering(params["session_id"], params["message"])}
        return super().call(method, **params)


@contextmanager
def teaching(data, sdk):
    runtime = build_runtime(
        load_config(data_dir=data),
        llm=sdk,
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            ConversationPlugin(),
            TeachingPlugin(),
        ],
    )
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.stop()


def source(data, sid, text):
    root = data / "sessions" / sid
    root.mkdir(parents=True)
    (root / "transcript.jsonl").write_text(
        json.dumps({"start": 0, "end": 4, "text": text}) + "\n", "utf-8"
    )


def start(runtime, sid):
    with navigation_scope(Navigation(class_id=sid)):
        result = runtime.ui.dispatch_action("teaching.start")
    assert result.ok, result.message
    return result.open_page.removeprefix("conversation:")


def send(runtime, conversation_id, text):
    return runtime.ui.dispatch_action(
        "conversation.send", {"conversation_id": conversation_id, "message": text}
    )


def answer(text):
    return {"type": "result", "result": {"final_message": text}}


def ready():
    return {"type": "event", "name": AgentEventType.RUN_READY, "data": {}}


def action_and_wait(runtime, conversation_id, action):
    updates = queue.Queue()
    subscription = runtime.bus.on("ui.changed", updates.put)
    try:
        result = action()
        assert result.ok, result.message
        wait_for_idle(runtime, conversation_id, updates)
    finally:
        subscription.cancel()


def wait_for_idle(runtime, conversation_id, updates):
    service = runtime.services.require("conversation")
    deadline = time.monotonic() + 5
    while service.is_busy(conversation_id):
        updates.get(timeout=max(0, deadline - time.monotonic()))


def test_teaching_uses_class_identity(tmp_path):
    legacy_id = "4bd1f7c9e250"
    legacy = tmp_path / "conversations" / legacy_id
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text(
        json.dumps(
            {
                "id": legacy_id,
                "kind": "teaching",
                "context": {"session_id": "lecture"},
            }
        ),
        "utf-8",
    )
    source(tmp_path, "lecture", "Lecture material")
    sdk = TeachingRuntime(lambda _sdk, _params: iter([answer("First reply")]))

    with teaching(tmp_path, sdk) as runtime:
        barrier = threading.Barrier(2)

        def open_lecture():
            barrier.wait(timeout=5)
            return start(runtime, "lecture")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(open_lecture)
            second = pool.submit(open_lecture)
            assert first.result() == second.result() == "lecture"
        assert start(runtime, "other") == "other"
        assert not runtime.ui.has_page(f"conversation:{legacy_id}")
        service = runtime.services.require("conversation")
        assert [row["id"] for row in service.for_class("lecture")] == ["lecture"]
        assert [row["id"] for row in service.for_class("other")] == ["other"]
        for sid in ("boot", "../escape", "path/segment", "path\\segment", "bad\x00id"):
            with navigation_scope(Navigation(class_id=sid)):
                result = runtime.ui.dispatch_action("teaching.start")
            assert not result.ok
            assert not result.open_page

        action_and_wait(
            runtime, "lecture", lambda: send(runtime, "lecture", "Question")
        )
        conversation = service.get("lecture")
        plan = conversation.directory / "plan.md"
        practice = conversation.directory / "practice.json"
        plan.write_text("# Lesson plan\n", "utf-8")
        practice.write_text(json.dumps(PRACTICE), "utf-8")
        assert start(runtime, "lecture") == "lecture"
        assert service.get("lecture").messages()[-1]["text"] == "First reply"

    with teaching(tmp_path, TeachingRuntime(None)) as runtime:
        assert runtime.ui.has_page("conversation:lecture")
        assert start(runtime, "lecture") == "lecture"
        service = runtime.services.require("conversation")
        conversation = service.get("lecture")
        assert [row["text"] for row in conversation.messages()] == [
            "Question",
            "First reply",
        ]
        assert (conversation.directory / "plan.md").read_text(
            "utf-8"
        ) == "# Lesson plan\n"
        assert (
            json.loads((conversation.directory / "practice.json").read_text("utf-8"))
            == PRACTICE
        )
        assert service.get("other").messages() == []
        assert [row["id"] for row in service.for_class("lecture")] == ["lecture"]


def test_plan_logs_before_publication(tmp_path):
    source(tmp_path, "lecture", "The independence criterion")
    writer_ready = threading.Event()
    reviewer_ready = threading.Event()
    review = threading.Event()
    publish = threading.Event()

    def plan(_sdk, _params):
        yield {
            "type": "event",
            "name": AgentEventType.EXECUTION,
            "data": {
                "block": {
                    "id": "tool",
                    "kind": ExecutionBlockKind.TOOL,
                    "status": ExecutionBlockStatus.RUNNING,
                    "name": "read",
                    "arguments": {"path": "source.md"},
                },
            },
        }
        writer_ready.set()
        assert review.wait(5)
        yield {
            "type": "event",
            "name": AgentEventType.FILE,
            "data": {"file": "plan.md", "previous": "", "content": "# Lesson plan\n"},
        }
        yield {
            "type": "event",
            "name": AgentEventType.REVIEWER,
            "data": {"reviewer_id": "review", "finished": False},
        }
        reviewer_ready.set()
        assert publish.wait(5)
        yield {
            "type": "event",
            "name": AgentEventType.REVIEWER,
            "data": {
                "reviewer_id": "review",
                "finished": True,
                "round": 1,
                "content": json.dumps({"correct": True, "findings": []}),
            },
        }
        yield {"type": "result", "result": {"review_passed": True}}

    def plan_controls(state):
        tab = next(tab for tab in state["right_tabs"] if tab["id"] == "teaching")
        panel = BeautifulSoup(tab["toolbox"][0]["blocks"][1]["html"], "html.parser")
        return {button["data-action"]: button for button in panel.select("button")}

    with teaching(tmp_path, TeachingRuntime(plan)) as runtime:
        with navigation_scope(Navigation(class_id="lecture")):
            controls = plan_controls(runtime.ui.state())
            assert not controls["teaching.read_plan"].has_attr("disabled")
            preview = runtime.ui.dispatch_action("teaching.read_plan")
            assert preview.ok
            assert (
                runtime.ui.state()["page_content"][preview.open_page][0]["text"]
                == "没有教案．"
            )
        service = runtime.services.require("conversation")
        assert service.get("lecture") is None
        conversation_id = "lecture"
        page = f"conversation:{conversation_id}"

        with navigation_scope(Navigation(class_id=conversation_id)):
            logs = runtime.ui.dispatch_action("teaching.logs")
        assert logs.ok and logs.open_page != page

        def activity():
            with navigation_scope(
                Navigation(page=logs.open_page, class_id=conversation_id)
            ):
                (log,) = runtime.ui.state()["page_content"][logs.open_page]
            return log

        updates = queue.Queue()
        subscription = runtime.bus.on("ui.changed", updates.put)
        try:
            with navigation_scope(Navigation(class_id=conversation_id)):
                opened = runtime.ui.dispatch_action(
                    "teaching.plan", json.loads(controls["teaching.plan"]["data-value"])
                )
                assert opened.ok and opened.open_page == page
            assert writer_ready.wait(5)
            with navigation_scope(Navigation(page=page, class_id=conversation_id)):
                _, composer = runtime.ui.state()["page_content"][page]
            assert "agents" not in composer
            assert "send_action" not in activity()
            (writer,) = activity()["agents"]
            assert writer["status"] == ExecutionStatus.RUNNING
            assert writer["blocks"][0]["arguments"]["path"] == "source.md"
            review.set()
            assert reviewer_ready.wait(5)
            _, reviewer = activity()["agents"]
            assert reviewer["status"] == ExecutionStatus.RUNNING
            with navigation_scope(
                Navigation(page=preview.open_page, class_id=conversation_id)
            ):
                state = runtime.ui.state()
                title, draft = state["page_content"][preview.open_page]
                assert title["text"] == "教案草稿"
                assert "<h1" in draft["html"] and "Lesson plan" in draft["html"]
                assert not plan_controls(state)["teaching.read_plan"].has_attr(
                    "disabled"
                )
            assert not (
                tmp_path / "conversations" / conversation_id / "plan.md"
            ).exists()
            publish.set()
            wait_for_idle(runtime, conversation_id, updates)
            writer, reviewer = activity()["agents"]
            assert writer["status"] == ExecutionStatus.COMPLETED
            assert reviewer["blocks"][-1]["report"]["correct"] is True
            with navigation_scope(
                Navigation(page=preview.open_page, class_id=conversation_id)
            ):
                (published,) = runtime.ui.state()["page_content"][preview.open_page]
                assert published["text"] == "# Lesson plan\n"
        finally:
            review.set()
            publish.set()
            subscription.cancel()


def test_plan_is_published_only_after_review(tmp_path):
    source(tmp_path, "lecture", "The independence criterion")
    verdicts = iter((True, False))

    def plan(sdk, params):
        session = sdk.sessions[params["session_id"]]
        assert session["class_id"] == "lecture"
        (target,) = session["meta"]["review"]["targets"]
        assert (
            "The independence criterion"
            in Path(session["files"]["source.md"]).read_text()
        )
        passed = next(verdicts)
        yield {
            "type": "event",
            "name": AgentEventType.FILE,
            "data": {
                "file": target,
                "previous": "",
                "content": "# Approved plan\n" if passed else "# Rejected plan\n",
            },
        }
        yield {"type": "result", "result": {"review_passed": passed}}

    with teaching(tmp_path, TeachingRuntime(plan)) as runtime:
        conversation_id = start(runtime, "lecture")
        service = runtime.services.require("conversation")
        conversation = service.get(conversation_id)
        plan_path = conversation.directory / "plan.md"

        def generate():
            return runtime.ui.dispatch_action(
                "teaching.plan", {"conversation_id": conversation_id}
            )

        action_and_wait(runtime, conversation_id, generate)
        assert plan_path.read_text() == "# Approved plan\n"
        action_and_wait(runtime, conversation_id, generate)
        assert plan_path.read_text() == "# Approved plan\n"
        assert "教案未通过审阅" in conversation.messages()[-1]["text"]
    with teaching(tmp_path, TeachingRuntime(None)) as runtime:
        with navigation_scope(Navigation(class_id="lecture")):
            result = runtime.ui.dispatch_action("teaching.read_plan")
            state = runtime.ui.state()
        status, draft, published = state["page_content"][result.open_page]
        assert status["text"] == "教案草稿"
        assert draft["text"] == "# Rejected plan\n"
        assert published["blocks"][0]["text"] == "# Approved plan\n"
        service = runtime.services.require("conversation")
        assert service.delete(conversation_id)
        assert not plan_path.exists()
        with navigation_scope(Navigation(page=result.open_page, class_id="lecture")):
            (empty,) = runtime.ui.state()["page_content"][result.open_page]
        assert empty["text"] == "没有教案．"


def test_restore_message_history_and_delete(tmp_path):
    source(tmp_path, "lecture", "Lecture-specific material")
    with teaching(
        tmp_path, TeachingRuntime(lambda _sdk, _params: iter([answer("Earlier reply")]))
    ) as runtime:
        conversation_id = start(runtime, "lecture")
        action_and_wait(
            runtime,
            conversation_id,
            lambda: send(runtime, conversation_id, "Earlier question"),
        )

    def resume(sdk, params):
        session = sdk.sessions[params["session_id"]]
        files = session["files"]
        assert set(session["readonly"]) == set(files) == {"source.md", "history.jsonl"}
        assert "Lecture-specific material" in Path(files["source.md"]).read_text()
        history = [
            json.loads(line)
            for line in Path(files["history.jsonl"]).read_text().splitlines()
        ]
        assert history == [
            {"role": "user", "text": "Earlier question"},
            {"role": "assistant", "text": "Earlier reply"},
        ]
        assert params["instruction"] == "Follow-up"
        yield answer("Continued reply")

    sdk = TeachingRuntime(resume)
    with teaching(tmp_path, sdk) as runtime:
        action_and_wait(
            runtime,
            conversation_id,
            lambda: send(runtime, conversation_id, "Follow-up"),
        )
        service = runtime.services.require("conversation")
        conversation = service.get(conversation_id)
        assert conversation.messages()[-1]["text"] == "Continued reply"
        result = runtime.ui.dispatch_action(
            "conversation.delete", {"id": conversation_id}
        )
        assert result.ok, result.message
        assert not conversation.directory.exists()
        assert not send(runtime, conversation_id, "New message").ok
    with teaching(tmp_path, TeachingRuntime(resume)) as restored:
        assert not restored.ui.has_page(f"conversation:{conversation_id}")


def test_steering_before_and_during_reply(tmp_path):
    source(tmp_path, "lecture", "Transcript")
    started = threading.Event()
    allow_ready = threading.Event()
    queued_delivered = threading.Event()
    interrupted = threading.Event()
    sdk_active = threading.Event()
    received = []

    def steer(session_id, text):
        if not sdk_active.is_set():
            return False
        received.append((session_id, text))
        if text == "Queued before ready":
            queued_delivered.set()
        else:
            interrupted.set()
        return True

    def respond(_sdk, _params):
        started.set()
        assert allow_ready.wait(5)
        sdk_active.set()
        yield ready()
        assert interrupted.wait(5)
        yield answer("Answer after interruption")

    sdk = TeachingRuntime(respond)
    sdk.steering = steer
    with teaching(tmp_path, sdk) as runtime:
        conversation_id = start(runtime, "lecture")
        updates = queue.Queue()
        runtime.bus.on("ui.changed", updates.put)
        try:
            assert send(runtime, conversation_id, "Initial question").ok
            assert started.wait(5)
            assert send(runtime, conversation_id, "Queued before ready").ok
            allow_ready.set()
            assert queued_delivered.wait(5)
            assert send(runtime, conversation_id, "Change the question").ok
            wait_for_idle(runtime, conversation_id, updates)
        finally:
            allow_ready.set()
            interrupted.set()
        assert received == [
            (sdk.runs[0]["session_id"], text)
            for text in ("Queued before ready", "Change the question")
        ]
        conversation = runtime.services.require("conversation").get(conversation_id)
        assert [row["text"] for row in conversation.messages()] == [
            "Initial question",
            "Queued before ready",
            "Change the question",
            "Answer after interruption",
        ]


def test_question_interrupts_plan_without_publishing(tmp_path):
    source(tmp_path, "lecture", "Transcript")
    planning = threading.Event()

    def respond(sdk, params):
        session_id = params["session_id"]
        if sdk.sessions[session_id]["role"] == "teaching_plan":
            planning.set()
            assert sdk.cancelled[session_id].wait(5)
            yield {"type": "result", "result": {"error": "Cancelled"}}
        else:
            assert params["instruction"] == "Answer this first"
            yield answer("Reply to question")

    with teaching(tmp_path, TeachingRuntime(respond)) as runtime:
        conversation_id = start(runtime, "lecture")
        assert runtime.ui.dispatch_action(
            "teaching.plan", {"conversation_id": conversation_id}
        ).ok
        assert planning.wait(5)
        assert not runtime.ui.dispatch_action(
            "conversation.delete", {"id": conversation_id}
        ).ok
        action_and_wait(
            runtime,
            conversation_id,
            lambda: send(runtime, conversation_id, "Answer this first"),
        )
        conversation = runtime.services.require("conversation").get(conversation_id)
        assert not (conversation.directory / "plan.md").exists()
        assert conversation.messages()[-1]["text"] == "Reply to question"


PRACTICE = [
    {
        "topic": "集合",
        "question": "怎样判断两个集合相等？",
        "hints": ["先看包含关系．", "检查两个方向．"],
        "answer": "两个集合互相包含．",
    },
    {
        "topic": "交集",
        "question": "怎样求两个集合的交集？",
        "hints": ["检查公共元素．"],
        "answer": "只保留共有的元素．",
    },
]


def practice_result():
    yield {
        "type": "event",
        "name": AgentEventType.FILE,
        "data": {
            "file": "practice.json",
            "previous": "",
            "content": json.dumps(PRACTICE, ensure_ascii=False),
        },
    }
    yield {"type": "result", "result": {"review_passed": True}}


def test_guided_practice_resumes_without_revealing_answers(tmp_path):
    source(tmp_path, "lecture", "集合、包含关系和交集")

    def respond(sdk, params):
        session = sdk.sessions[params["session_id"]]
        if session["role"] == "teaching_plan":
            review = session["meta"]["review"]
            assert review["targets"] == ["practice.json"]
            assert review["sources"] == ["source.md"]
            yield from practice_result()
        elif session["role"] == "teaching_assess":
            reply = json.loads(params["instruction"])["student_reply"]
            yield answer(
                {"不会": "incorrect", "坏的响应": "unexpected", "答对": "correct"}[
                    reply
                ]
            )
        else:
            assert "practice.json" not in session["files"]
            assert PRACTICE[0]["answer"] not in params["instruction"]
            if "选出理解" in params["instruction"]:
                yield answer("什么是子集？")
            else:
                assert "前置检查题：什么是子集？" in params["instruction"]
                yield answer("检查每个元素是否属于另一集合．")

    def press(runtime, conversation, action, turn=None):
        if turn is None:
            turn = max(
                (
                    i
                    for i, row in enumerate(conversation.messages())
                    if row["role"] == "assistant"
                ),
                default=-1,
            )
        with navigation_scope(Navigation(class_id="other")):
            action_and_wait(
                runtime,
                conversation.id,
                lambda: runtime.ui.dispatch_action(
                    f"teaching.{action}",
                    {"conversation_id": conversation.id, "turn": turn},
                ),
            )

    def submit(runtime, conversation, text):
        action_and_wait(
            runtime, conversation.id, lambda: send(runtime, conversation.id, text)
        )

    def conversation_page(runtime, sid):
        page = f"conversation:{sid}"
        with navigation_scope(Navigation(class_id=sid, page=page)):
            return runtime.ui.state()["page_content"][page]

    with teaching(tmp_path, TeachingRuntime(respond)) as runtime:
        conversation_id = start(runtime, "lecture")
        other_id = start(runtime, "other")
        conversations = runtime.services.require("conversation")
        conversation = conversations.get(conversation_id)
        press(runtime, conversation, "practice")
        assert conversation.messages()[-1]["text"] == PRACTICE[0]["question"]
        history, composer = conversation_page(runtime, conversation_id)
        assert PRACTICE[0]["question"] in history["html"]
        assert PRACTICE[0]["answer"] not in history["html"]
        assert composer["send_label"] == "提交答案"
        press(runtime, conversation, "hint")
        assert conversation.messages()[-1]["text"] == PRACTICE[0]["hints"][0]
        press(runtime, conversation, "hint", turn=0)
        assert "教学对话已有更新" in conversation.messages()[-1]["text"]
        submit(runtime, conversation, "不会")
        assert "继续尝试" in conversation.messages()[-1]["text"]
        submit(runtime, conversation, "坏的响应")
        assert "未能评阅答案" in conversation.messages()[-1]["text"]
        press(runtime, conversation, "prerequisite")
        assert "什么是子集？" in conversation.messages()[-1]["text"]
        submit(runtime, conversation, "元素都属于另一集合")
        assert conversation.messages()[-1]["text"].endswith(PRACTICE[0]["question"])
        assert all(
            PRACTICE[0]["answer"] not in row["text"] for row in conversation.messages()
        )
        assert conversations.get(other_id).messages() == []
        press(runtime, conversation, "pause")

    with teaching(tmp_path, TeachingRuntime(respond)) as runtime:
        conversation = runtime.services.require("conversation").get(conversation_id)
        press(runtime, conversation, "practice")
        assert conversation.messages()[-1]["text"] == PRACTICE[0]["question"]
        press(runtime, conversation, "hint")
        assert conversation.messages()[-1]["text"] == PRACTICE[0]["hints"][1]
        press(runtime, conversation, "hint")
        assert "提示已用完" in conversation.messages()[-1]["text"]
        press(runtime, conversation, "explain")
        assert (
            conversation.messages()[-1]["text"]
            == f"{PRACTICE[0]['answer']}\n\n{PRACTICE[1]['question']}"
        )
        submit(runtime, conversation, "答对")
        assert "分步练习已完成" in conversation.messages()[-1]["text"]
        _, composer = conversation_page(runtime, conversation_id)
        assert composer["send_label"] == "发送"
        press(runtime, conversation, "practice")
        press(runtime, conversation, "skip")
        assert conversation.messages()[-1]["text"].endswith(PRACTICE[1]["question"])
