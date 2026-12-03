"""Guide a lesson with class sources and an optional reviewed plan."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import TYPE_CHECKING

from core.agent_types import AgentEvent, AgentEventType, AgentRunResult, AgentToolName
from core.class_material import collect_material, render
from core.file_access import publication_lock
from core.navigation import current_navigation
from core.note_document import strip_blocks
from core.plugin import Plugin, PluginContext
from core.ui import BlockType, Side
from core.workspace import FileWorkspace

from .prompts import (
    PLAN_INSTRUCTION,
    REVIEW_INSTRUCTION,
    REVIEW_PROMPT,
    TUTOR_PROMPT,
)

if TYPE_CHECKING:
    from plugins.conversation.plugin import Conversation

KIND = "teaching"
PLAN_ROLE = "teaching_plan"
REVIEW_ROLE = "teaching_review"
PLAN_NAME = "plan.md"
SOURCE_NAME = "source.md"
HISTORY_NAME = "history.jsonl"
HISTORY_CHARS = 8000
REVIEW_ROUNDS = 3
READ_TOOLS = (AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB)


@dataclass(slots=True)
class ActiveRun:
    session_id: str
    planning: bool
    interrupted: bool = False


def _recent_history(conversation: Conversation) -> str:
    remaining = HISTORY_CHARS
    history = []
    # Admission adds the current user message before the worker starts.
    messages = conversation.messages()
    for index in range(len(messages) - 2, -1, -1):
        row = messages[index]
        if row["role"] not in {"user", "assistant"} or not row.get("text"):
            continue
        text = row["text"][-remaining:]
        history.append(
            json.dumps({"role": row["role"], "text": text}, ensure_ascii=False)
        )
        remaining -= len(text)
        if not remaining:
            break
    return "\n".join(reversed(history))


class TeachingPlugin(Plugin):
    id = KIND
    requires = ("agent", "conversation")
    action_namespace = KIND

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.agent = ctx.require("agent")
        self.conversations = ctx.require("conversation")
        self._lock = Lock()
        self._active: dict[str, ActiveRun] = {}
        self._stopping = False
        for role, title in (
            (KIND, "交互式教学"),
            (PLAN_ROLE, "教案写作"),
            (REVIEW_ROLE, "教案审阅"),
        ):
            ctx.llm.register_role(self.id, role, title)
        self.conversations.register_provider(
            KIND, self._reply, self._controls, interrupt=self._interrupt
        )
        ctx.ui.register_action("teaching.start", self._start, plugin_id=self.id)
        ctx.ui.register_action("teaching.plan", self._plan, plugin_id=self.id)
        ctx.ui.add_tab(Side.RIGHT, KIND, "交互式教学", order=21, plugin_id=self.id)
        ctx.ui.add_toolbox_item(
            KIND, "teaching.entry", "", render=self._entry, plugin_id=self.id
        )

    def teardown(self) -> None:
        with self._lock:
            self._stopping = True
            sessions = tuple(run.session_id for run in self._active.values())
        for session_id in sessions:
            try:
                self.agent.cancel(session_id)
            except KeyError:
                pass  # The run closed its session.
            except RuntimeError:
                self.ctx.logger.exception(
                    "Could not cancel teaching run %s", session_id
                )
        self.conversations.unregister_provider(KIND)

    def _entry(self) -> list[dict]:
        if not current_navigation().class_id:
            return []
        return [
            {
                "type": BlockType.BUTTONS,
                "buttons": [
                    {
                        "label": "新建教学对话",
                        "action": "teaching.start",
                        "class": "btn-solid theme-primary",
                    },
                ],
            }
        ]

    def _start(self, _payload: dict) -> dict:
        navigation = current_navigation()
        sid = navigation.class_id
        if not sid or sid in {".", "..", "boot"} or Path(sid).name != sid:
            return {"ok": False, "message": "请先选择课次．"}
        class_title = navigation.class_meta.get("label") or sid
        conversation_id = self.conversations.create(
            KIND,
            f"{class_title} 交互式教学",
            {
                "session_id": sid,
                "session_title": class_title,
                "course": navigation.class_meta.get("name"),
            },
        )
        return {"ok": True, "open_page": f"conversation:{conversation_id}"}

    def _controls(self, conversation: Conversation) -> list[dict]:
        try:
            plan = (conversation.directory / PLAN_NAME).read_text("utf-8")
        except FileNotFoundError:
            plan = ""
        blocks = [
            {
                "type": BlockType.BUTTONS,
                "id": "teaching.controls",
                "buttons": [
                    {
                        "label": "重写教案" if plan else "生成教案",
                        "action": "teaching.plan",
                        "value": {"conversation_id": conversation.id},
                        "class": "btn-outline theme-primary btn-sm",
                        "disabled": self.conversations.is_busy(conversation.id),
                    },
                ],
            }
        ]
        if plan:
            blocks.append(
                {
                    "type": BlockType.DISCLOSURE,
                    "id": "teaching.plan",
                    "title": "教案",
                    "blocks": [{"type": BlockType.MARKDOWN, "text": plan}],
                }
            )
        return blocks

    def _plan(self, payload: dict) -> dict:
        conversation_id = str(payload.get("conversation_id") or "")
        conversation = self.conversations.get(conversation_id)
        if conversation is None or conversation.kind != KIND:
            return {"ok": False, "message": "教学对话已不存在．"}
        return self.conversations.submit(conversation_id, self._generate_plan)

    def _source(self, conversation: Conversation, directory: Path) -> FileWorkspace:
        sid = conversation.context["session_id"]
        source = render(collect_material(self.ctx, sid))
        if not source:
            notes = self.ctx.data_dir / "sessions" / sid / "notes"
            with publication_lock(notes):
                knowledge = notes / "note_knowledge.md"
                if knowledge.is_file():
                    source = strip_blocks(knowledge.read_text("utf-8")).strip()
        if not source:
            raise ValueError("该课次没有教学材料．请先处理课次．")
        path = directory / SOURCE_NAME
        path.write_text(source, "utf-8")
        return FileWorkspace({SOURCE_NAME: path}, readonly=(SOURCE_NAME,))

    @contextmanager
    def _session(
        self, conversation: Conversation, workspace: FileWorkspace, *, planning: bool
    ) -> Generator[ActiveRun]:
        with self._lock:
            if self._stopping:
                raise RuntimeError("交互式教学已停止．")
        session = self.agent.create_session(
            name=conversation.title,
            class_id=conversation.context["session_id"],
            role=PLAN_ROLE if planning else KIND,
            system_prompt=None if planning else TUTOR_PROMPT,
            workspace=workspace,
            student_source=None
            if planning
            else partial(self.conversations.user_messages, conversation.id),
            tools=[*READ_TOOLS, AgentToolName.WRITE, AgentToolName.EDIT]
            if planning
            else list(READ_TOOLS),
            meta={
                "review": {
                    "role": REVIEW_ROLE,
                    "system": REVIEW_PROMPT,
                    "prompt": REVIEW_INSTRUCTION,
                    "targets": [PLAN_NAME],
                    "sources": [SOURCE_NAME],
                    "maxRounds": REVIEW_ROUNDS,
                }
            }
            if planning
            else None,
        )
        active = ActiveRun(session.id, planning)
        try:
            with self._lock:
                if self._stopping:
                    raise RuntimeError("交互式教学已停止．")
                self._active[conversation.id] = active
            yield active
        finally:
            with self._lock:
                self._active.pop(conversation.id, None)
            self.agent.close(session.id)

    def _run(
        self, conversation: Conversation, active: ActiveRun, instruction: str
    ) -> AgentRunResult:
        def on_event(event: AgentEvent) -> None:
            if event.type == AgentEventType.RUN_READY:
                self.conversations.interrupt_pending(conversation.id)

        return self.agent.run(active.session_id, instruction, on_event=on_event)

    def _interrupt(self, conversation: Conversation, text: str) -> bool:
        with self._lock:
            active = self._active.get(conversation.id)
            if active is None or active.interrupted or self._stopping:
                return False
            if active.planning:
                active.interrupted = True
        if active.planning:
            # Reply to the student instead of passing the question to the plan writer.
            self.agent.cancel(active.session_id)
            return False
        return self.agent.message(active.session_id, text)["accepted"]

    def _reply(self, conversation: Conversation, text: str) -> None:
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            workspace = self._source(conversation, directory)
            plan = conversation.directory / PLAN_NAME
            if plan.is_file():
                workspace.register(PLAN_NAME, plan, readonly=True)
            history = _recent_history(conversation)
            if history:
                path = directory / HISTORY_NAME
                path.write_text(history, "utf-8")
                workspace.register(HISTORY_NAME, path, readonly=True)
            with self._session(conversation, workspace, planning=False) as active:
                result = self._run(conversation, active, text)
            if result.error:
                raise RuntimeError(result.error)
            if not result.final_message.strip():
                raise RuntimeError("未收到教学回答．请重新发送．")
            self.conversations.append(
                conversation.id, "assistant", result.final_message
            )

    def _generate_plan(self, conversation: Conversation) -> None:
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            workspace = self._source(conversation, directory)
            candidate = directory / PLAN_NAME
            candidate.touch()
            workspace.register(PLAN_NAME, candidate)
            published = FileWorkspace({PLAN_NAME: conversation.directory / PLAN_NAME})
            with self._session(conversation, workspace, planning=True) as active:
                result = self._run(conversation, active, PLAN_INSTRUCTION)
                with self._lock:
                    if active.interrupted or self._stopping:
                        return
                    if result.error:
                        raise RuntimeError(result.error)
                    if not result.review_passed:
                        raise RuntimeError("教案未通过审阅．")
                    plan = candidate.read_text("utf-8")
                    if not plan.strip():
                        raise RuntimeError("教案为空．请重新生成．")
                    published.write(PLAN_NAME, plan)
