"""Guide a lesson with class sources and an optional reviewed plan."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from functools import partial
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from weakref import WeakKeyDictionary
from typing import TYPE_CHECKING
from enum import StrEnum
from typing import Any

from core.agent_activity import apply_execution_event, execution_agent
from core.agent_types import (
    AgentEvent,
    AgentEventType,
    AgentRunResult,
    AgentToolName,
    ExecutionBlockStatus,
    ExecutionRole,
    ExecutionStatus,
)
from core.class_material import collect_material, render
from core.file_access import publication_lock
from core.navigation import current_navigation
from core.note_document import strip_blocks
from core.plugin import Plugin, PluginContext
from core.ui import BlockType, Side
from core.workspace import FileWorkspace
from plugins.conversation.plugin import MISSING_CONVERSATION

from .practice import (
    PRACTICE_NAME,
    Progress,
    Step,
    TeachingTurn,
    Verdict,
    assessment_input,
    parse_steps,
    split_question,
)
from .prompts import (
    ASSESS_PROMPT,
    PRACTICE_INSTRUCTION,
    PRACTICE_REVIEW,
    PREREQUISITE_PROMPT,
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
ASSESS_ROLE = "teaching_assess"
PLAN_NAME = "plan.md"
PLAN_DRAFT_NAME = "plan.draft.md"
SOURCE_NAME = "source.md"
HISTORY_NAME = "history.jsonl"
HISTORY_CHARS = 8000
REVIEW_ROUNDS = 3
READ_TOOLS = (AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB)


class TeachingAction(StrEnum):
    PRACTICE = "teaching.practice"
    PAUSE = "teaching.pause"
    HINT = "teaching.hint"
    EXPLAIN = "teaching.explain"
    SKIP = "teaching.skip"
    PREREQUISITE = "teaching.prerequisite"


@dataclass(slots=True)
class ActiveRun:
    session_id: str
    steer: bool
    agents: dict[str, Any]
    last_refresh: float = 0
    interrupted: bool = False


def _recent_history(messages: list[dict[str, Any]]) -> str:
    remaining = HISTORY_CHARS
    history = []
    for row in reversed(messages):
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
    provides = ("teaching.page",)
    action_namespace = KIND

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.agent = ctx.require("agent")
        self.conversations = ctx.require("conversation")
        self._lock = Lock()
        self._active: dict[str, ActiveRun] = {}
        self._activities: WeakKeyDictionary[Conversation, ActiveRun] = (
            WeakKeyDictionary()
        )
        self._stopping = False
        for role, title in (
            (KIND, "交互式教学"),
            (PLAN_ROLE, "教学文稿写作"),
            (REVIEW_ROLE, "教学文稿审阅"),
            (ASSESS_ROLE, "练习评阅"),
        ):
            ctx.llm.register_role(self.id, role, title)
        ctx.register_service("teaching.page", self._page)
        self.conversations.register_provider(
            KIND, self._reply, render=self._render, interrupt=self._interrupt
        )
        ctx.ui.register_action("teaching.start", self._start, plugin_id=self.id)
        ctx.ui.register_action("teaching.plan", self._plan, plugin_id=self.id)
        ctx.ui.register_action(
            "teaching.read_plan", partial(self._open_page, "plan"), plugin_id=self.id
        )
        ctx.ui.register_action(
            "teaching.logs", partial(self._open_page, "logs"), plugin_id=self.id
        )
        for action in TeachingAction:
            ctx.ui.register_action(
                action, partial(self._action, action), plugin_id=self.id
            )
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

    def _open_page(self, kind: str, _payload: dict) -> dict:
        sid = current_navigation().class_id
        if not sid:
            return {"ok": False, "message": "请先选择课次．"}
        return {"ok": True, "open_page": self._page(sid, kind)}

    def _page(self, sid: str, kind: str) -> str:
        page = f"teaching:{kind}:{sid}"
        title, render_page = (
            ("Agent 日志", self._render_logs)
            if kind == "logs"
            else ("教案", self._render_plan)
        )
        conversation = self.conversations.get(sid)
        navigation = current_navigation()
        label = (
            conversation.context.get("session_title")
            if conversation is not None and conversation.kind == KIND
            else navigation.class_meta.get("label")
            if navigation.class_id == sid
            else ""
        )
        with self._lock:
            if not self.ctx.ui.has_page(page):
                self.ctx.ui.add_page(
                    page,
                    f"{title} · {label or sid}",
                    render=partial(render_page, sid),
                    plugin_id=self.id,
                )
        return page

    def _render_plan(self, sid: str) -> list[dict]:
        conversation = self.conversations.get(sid)
        draft = plan = ""
        if conversation is not None and conversation.kind == KIND:
            directory = conversation.directory

            def read(name: str) -> str:
                try:
                    return (directory / name).read_text("utf-8")
                except FileNotFoundError:
                    return ""

            with self._lock:
                draft = read(PLAN_DRAFT_NAME)
                plan = read(PLAN_NAME)
        if not draft.strip():
            if plan:
                return [{"type": BlockType.MARKDOWN, "text": plan}]
            return [{"type": BlockType.TEXT, "text": "没有教案．"}]
        blocks = [
            {"type": BlockType.TEXT, "text": "教案草稿"},
            {"type": BlockType.MARKDOWN, "text": draft},
        ]
        if plan:
            blocks.append(
                {
                    "type": BlockType.DISCLOSURE,
                    "title": "审阅通过的教案",
                    "blocks": [{"type": BlockType.MARKDOWN, "text": plan}],
                }
            )
        return blocks

    def _start(self, _payload: dict) -> dict:
        navigation = current_navigation()
        sid = navigation.class_id
        if not sid:
            return {"ok": False, "message": "请先选择课次．"}
        try:
            self._ensure_conversation(sid)
        except ValueError:
            return {"ok": False, "message": "课次 ID 无效．请重新选择课次．"}
        return {"ok": True, "open_page": f"conversation:{sid}"}

    def _ensure_conversation(self, sid: str) -> None:
        meta = current_navigation().class_meta
        label = meta.get("label") or sid
        self.conversations.open_teaching(
            sid,
            f"{label} 交互式教学",
            {"session_title": label, "course": meta.get("name")},
        )

    def _render(self, conversation: Conversation, messages: list[dict]) -> list[dict]:
        turn = TeachingTurn.from_messages(messages)
        answering = (
            turn.prerequisite
            or self._current_step(conversation, turn.progress) is not None
        )
        return [
            {
                "type": BlockType.AGENT_ACTIVITY,
                "id": "teaching.composer",
                "composer_only": True,
                "send_action": "conversation.send",
                "send_values": {"conversation_id": conversation.id},
                "send_to_agent": False,
                "send_label": "提交答案" if answering else "发送",
                "input_label": "答案" if answering else "消息",
            },
        ]

    def _render_logs(self, sid: str) -> list[dict]:
        conversation = self.conversations.get(sid)
        with self._lock:
            run = (
                self._activities.get(conversation) if conversation is not None else None
            )
            if run is None:
                return [{"type": BlockType.TEXT, "text": "没有 Agent 日志．"}]
            agents = [
                {**agent, "blocks": list(agent["blocks"])}
                for agent in run.agents.values()
            ]
        return [
            {
                "type": BlockType.AGENT_ACTIVITY,
                "id": "teaching.activity",
                "agents": agents,
            }
        ]

    def _entry(self) -> list[dict]:
        sid = current_navigation().class_id
        if not sid:
            return []
        conversation = self.conversations.get(sid)
        if conversation is not None and conversation.kind != KIND:
            return []
        plan = (
            conversation is not None and (conversation.directory / PLAN_NAME).is_file()
        )
        turn = TeachingTurn.from_messages(
            conversation.messages() if conversation else []
        )
        progress = turn.progress
        steps = (
            self._steps(conversation) if conversation and progress is not None else []
        )
        active = (
            progress is not None and not progress.paused and progress.step < len(steps)
        )
        busy = self.conversations.is_busy(sid)

        values = escape(
            json.dumps({"conversation_id": sid, "turn": turn.index}), quote=True
        )

        def button(label, action, style="btn-solid theme-secondary", *, write=True):
            disabled = " disabled" if write and busy else ""
            return (
                f'<button type="button" class="{style}" data-action="{action}" '
                f'data-value="{values}"{disabled}>{label}</button>'
            )

        def panel(title, buttons, status=""):
            badge = (
                f'<span class="badge theme-secondary" role="status">{escape(status)}</span>'
                if status
                else ""
            )
            return {
                "type": BlockType.HTML,
                "html": f"""<section class="sidebar-section" aria-label="{title}">
              <div class="d-flex align-items-center justify-content-between gap-2">
                <h3 class="ui-title mb-0">{title}</h3>
                {badge}
              </div>
              <div class="d-flex flex-wrap align-items-center gap-2 mt-3">
                {"".join(buttons)}
              </div>
            </section>""",
            }

        dialogue = [
            button(
                "打开教学对话",
                "teaching.start",
                "btn-outline theme-primary",
                write=False,
            ),
            button(
                "查看 Agent 日志",
                "teaching.logs",
                "btn-outline theme-secondary",
                write=False,
            ),
        ]
        if active:
            dialogue.extend(
                [
                    button("跳过此题", TeachingAction.SKIP),
                    button("暂停练习", TeachingAction.PAUSE),
                ]
            )
        else:
            label = "开始分步练习"
            if progress is not None:
                label = "继续练习" if progress.step < len(steps) else "重做练习"
            dialogue.append(
                button(label, TeachingAction.PRACTICE, "btn-solid theme-primary")
            )
        if turn.question:
            dialogue.extend(
                [
                    button("给提示", TeachingAction.HINT),
                    button("直接讲解", TeachingAction.EXPLAIN),
                ]
            )
        if turn.index >= 0 and not turn.prerequisite:
            dialogue.append(button("检查前置知识", TeachingAction.PREREQUISITE))
        status = ""
        if progress is not None:
            if progress.step >= len(steps):
                status = "分步练习已完成"
            elif progress.paused:
                status = "分步练习已暂停"
            else:
                status = f"第 {progress.step + 1}/{len(steps)} 步 · {steps[progress.step].topic}"
        return [
            panel("教学对话", dialogue, status),
            panel(
                "教案",
                [
                    button(
                        "查看教案",
                        "teaching.read_plan",
                        "btn-outline theme-primary",
                        write=False,
                    ),
                    button(
                        "重写教案" if plan else "生成教案",
                        "teaching.plan",
                        "btn-solid theme-primary",
                    ),
                ],
            ),
        ]

    def _plan(self, payload: dict) -> dict:
        return self._submit(payload, self._generate_plan)

    def _submit(self, payload: dict, work: Callable[[Conversation], None]) -> dict:
        navigation = current_navigation()
        sid = str(payload.get("conversation_id") or navigation.class_id)
        conversation = self.conversations.get(sid)
        if conversation is None and sid and sid == navigation.class_id:
            self._ensure_conversation(sid)
        elif conversation is None or conversation.kind != KIND:
            return {"ok": False, "message": MISSING_CONVERSATION}
        result = self.conversations.submit(sid, work)
        if result["ok"]:
            result["open_page"] = f"conversation:{sid}"
        return result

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
        self,
        conversation: Conversation,
        workspace: FileWorkspace,
        *,
        role: str,
        system: str = "",
        target: str = "",
        review: str = "",
        steer: bool = False,
    ) -> Generator[ActiveRun]:
        with self._lock:
            if self._stopping:
                raise RuntimeError("交互式教学已停止．")
        session = self.agent.create_session(
            name=conversation.title,
            class_id=conversation.context["session_id"],
            role=role,
            system_prompt=system,
            workspace=workspace,
            student_source=partial(self.conversations.user_messages, conversation.id)
            if role == KIND
            else None,
            tools=(
                [*READ_TOOLS, AgentToolName.WRITE, AgentToolName.EDIT]
                if target
                else list(READ_TOOLS)
                if workspace.names
                else []
            ),
            meta={
                "review": {
                    "role": REVIEW_ROLE,
                    "system": REVIEW_PROMPT,
                    "prompt": review,
                    "targets": [target],
                    "sources": list(workspace.readonly),
                    "maxRounds": REVIEW_ROUNDS,
                }
            }
            if target
            else None,
        )
        if role == PLAN_ROLE:
            operation = "生成分步练习" if target == PRACTICE_NAME else "生成教案"
        else:
            operation = "练习评阅" if role == ASSESS_ROLE else "教学回答"
        writer = execution_agent(
            "main", ExecutionRole.WRITER, "交互式教学", session.model
        )
        writer["operation"] = operation
        active = ActiveRun(session.id, steer, {"main": writer})
        try:
            with self._lock:
                if self._stopping:
                    raise RuntimeError("交互式教学已停止．")
                self._active[conversation.id] = active
                self._activities[conversation] = active
            self.ctx.ui.refresh("teaching.activity")
            yield active
        except Exception:
            self._finish_activity(active, ExecutionStatus.FAILED)
            raise
        else:
            self._finish_activity(active, writer["status"])
        finally:
            with self._lock:
                self._active.pop(conversation.id, None)
            self.agent.close(session.id)

    def _finish_activity(self, active: ActiveRun, status: ExecutionStatus) -> None:
        with self._lock:
            if active.interrupted:
                status = ExecutionStatus.CANCELLED
            active.agents["main"]["status"] = status
            for agent in active.agents.values():
                if agent["status"] == ExecutionStatus.RUNNING:
                    agent["status"] = status
                agent["blocks"] = [
                    {**block, "status": ExecutionBlockStatus(agent["status"])}
                    if block["status"]
                    in (ExecutionBlockStatus.RUNNING, ExecutionBlockStatus.STREAMING)
                    else block
                    for block in agent["blocks"]
                ]
        self.ctx.ui.refresh("teaching.activity")

    def _run(
        self, conversation: Conversation, active: ActiveRun, instruction: str
    ) -> AgentRunResult:
        def on_event(event: AgentEvent) -> None:
            if event.type == AgentEventType.RUN_READY:
                self.conversations.interrupt_pending(conversation.id)
            if event.type not in (
                AgentEventType.EXECUTION,
                AgentEventType.FILE,
                AgentEventType.REVIEWER,
            ):
                return
            with self._lock:
                apply_execution_event(
                    active.agents, event.type, event.data, reviewer_label="教学文稿审阅"
                )
                now = monotonic()
                refresh = (
                    now - active.last_refresh >= 0.25
                    or event.type != AgentEventType.EXECUTION
                )
                if refresh:
                    active.last_refresh = now
            if refresh:
                self.ctx.ui.refresh("teaching.activity")

        result = self.agent.run(active.session_id, instruction, on_event=on_event)
        with self._lock:
            active.agents["main"]["status"] = (
                ExecutionStatus.FAILED if result.error else ExecutionStatus.COMPLETED
            )
        return result

    def _interrupt(self, conversation: Conversation, text: str) -> bool:
        with self._lock:
            active = self._active.get(conversation.id)
            if active is None or active.interrupted or self._stopping:
                return False
            if not active.steer:
                active.interrupted = True
        if not active.steer:
            self.agent.cancel(active.session_id)
            return False
        return self.agent.message(active.session_id, text)["accepted"]

    def _generate_plan(self, conversation: Conversation) -> None:
        self._write_reviewed(
            conversation, PLAN_NAME, PLAN_INSTRUCTION, REVIEW_INSTRUCTION
        )

    def _write_reviewed(
        self, conversation: Conversation, target: str, instruction: str, review: str
    ) -> list[Step] | None:
        kind = "分步练习" if target == PRACTICE_NAME else "教案"
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            workspace = self._source(conversation, directory)
            if target == PRACTICE_NAME:
                plan = conversation.directory / PLAN_NAME
                if plan.is_file():
                    workspace.register(PLAN_NAME, plan, readonly=True)
            candidate = (
                conversation.directory / PLAN_DRAFT_NAME
                if target == PLAN_NAME
                else directory / target
            )
            candidate.touch()
            workspace.register(target, candidate)
            published = conversation.directory / target
            with self._session(
                conversation, workspace, role=PLAN_ROLE, target=target, review=review
            ) as active:
                result = self._run(conversation, active, instruction)
                with self._lock:
                    if active.interrupted or self._stopping:
                        return None
                    if result.error:
                        raise RuntimeError(result.error)
                    if not result.review_passed:
                        raise RuntimeError(f"{kind}未通过审阅．")
                    content = candidate.read_text("utf-8")
                    if not content.strip():
                        raise RuntimeError(f"{kind}为空．请重新生成．")
                    if target == PLAN_NAME:
                        candidate.replace(published)
                        return None
                    steps = parse_steps(content)
                    FileWorkspace({target: published}).write(target, content)
                    return steps

    def _reply(self, conversation: Conversation, text: str) -> None:
        messages = conversation.messages()
        turn = TeachingTurn.from_messages(messages)
        active = self._current_step(conversation, turn.progress)
        if turn.prerequisite:
            prompt = (
                "学生正在回答前置检查题．根据答案补充缺少的前置知识，再衔接原来的主题．"
                f"\n前置检查题：{turn.question}\n学生消息：{text}"
            )
            self._tutor(conversation, messages[:-1], prompt, resume=active, steer=False)
        elif active is not None and turn.progress is not None:
            self._assess(conversation, messages[:-1], turn.progress, active, text)
        else:
            self._tutor(conversation, messages[:-1], text)

    def _tutor(
        self,
        conversation: Conversation,
        messages: list[dict],
        instruction: str,
        *,
        resume: Step | None = None,
        ask_prerequisite: bool = False,
        preserve_question: TeachingTurn | None = None,
        steer: bool = True,
    ) -> None:
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            workspace = self._source(conversation, directory)
            plan = conversation.directory / PLAN_NAME
            if not resume and plan.is_file():
                workspace.register(PLAN_NAME, plan, readonly=True)
            history = _recent_history(messages)
            if history:
                path = directory / HISTORY_NAME
                path.write_text(history, "utf-8")
                workspace.register(HISTORY_NAME, path, readonly=True)
            system = TUTOR_PROMPT
            if resume and not ask_prerequisite:
                system += "\n解释学生卡住的概念，不给出本题答案，不提出新题．"
            with self._session(
                conversation, workspace, role=KIND, system=system, steer=steer
            ) as run:
                result = self._run(conversation, run, instruction)
        if run.interrupted:
            return
        if result.error:
            raise RuntimeError(result.error)
        reply = result.final_message.strip()
        if not reply:
            raise RuntimeError("未收到教学回答．请重新发送．")
        body, question = split_question(reply)
        if ask_prerequisite:
            self._say(
                conversation,
                "前置知识检查",
                question=question or body,
                prerequisite=True,
            )
        elif preserve_question is not None:
            self._say(
                conversation,
                body or question,
                question=preserve_question.question,
                prerequisite=preserve_question.prerequisite,
                show_question=False,
            )
        elif resume:
            if not body:
                raise RuntimeError("未收到教学回答．请重新发送．")
            self._say(conversation, body, question=resume.question)
        else:
            self._say(conversation, body, question=question)

    def _action(self, action: TeachingAction, payload: dict) -> dict:
        return self._submit(payload, partial(self._teach, action, payload.get("turn")))

    def _teach(
        self, action: TeachingAction, expected: object, conversation: Conversation
    ) -> None:
        messages = conversation.messages()
        turn = TeachingTurn.from_messages(messages)
        if expected != turn.index:
            raise ValueError("教学对话已有更新．请重新选择操作．")
        progress = turn.progress or Progress()
        steps = self._steps(conversation)
        active = self._current_step(conversation, turn.progress, steps)
        if action == TeachingAction.PRACTICE and active is None:
            if not steps:
                steps = self._write_reviewed(
                    conversation, PRACTICE_NAME, PRACTICE_INSTRUCTION, PRACTICE_REVIEW
                )
                if steps is None:
                    return
            resumed = (
                replace(progress, paused=False)
                if progress.step < len(steps)
                else Progress()
            )
            self._show_step(conversation, steps, resumed)
        elif action == TeachingAction.PAUSE and active:
            self._say(
                conversation,
                "已暂停分步练习．",
                progress=replace(progress, paused=True),
            )
        elif action == TeachingAction.SKIP and active:
            self._show_step(
                conversation, steps, Progress(progress.step + 1), "已跳过此题．"
            )
        elif (
            action == TeachingAction.PREREQUISITE
            and turn.index >= 0
            and not turn.prerequisite
        ):
            self._tutor(
                conversation,
                messages,
                f"{PREREQUISITE_PROMPT}\n当前题目：{turn.question}"
                if turn.question
                else PREREQUISITE_PROMPT,
                ask_prerequisite=True,
                resume=active,
                steer=False,
            )
        elif turn.question and action in (TeachingAction.HINT, TeachingAction.EXPLAIN):
            if active and not turn.prerequisite:
                if action == TeachingAction.EXPLAIN:
                    self._show_step(
                        conversation, steps, Progress(progress.step + 1), active.answer
                    )
                elif progress.hint < len(active.hints):
                    self._say(
                        conversation,
                        active.hints[progress.hint],
                        question=active.question,
                        progress=replace(progress, hint=progress.hint + 1),
                        show_question=False,
                    )
                else:
                    self._say(
                        conversation,
                        "提示已用完．可继续作答或选择「直接讲解」．",
                        question=active.question,
                        show_question=False,
                    )
            else:
                direction = (
                    "给出一个提示，不给答案．"
                    if action == TeachingAction.HINT
                    else "直接讲解这道题并说明依据．"
                )
                self._tutor(
                    conversation,
                    messages,
                    f"{direction}\n题目：{turn.question}",
                    resume=active,
                    preserve_question=turn if action == TeachingAction.HINT else None,
                    steer=False,
                )
        else:
            raise ValueError("教学对话没有可执行的题目操作．")

    def _assess(
        self,
        conversation: Conversation,
        messages: list[dict],
        progress: Progress,
        step: Step,
        text: str,
    ) -> None:
        with self._session(
            conversation, FileWorkspace(), role=ASSESS_ROLE, system=ASSESS_PROMPT
        ) as run:
            result = self._run(conversation, run, assessment_input(step, text))
        if run.interrupted:
            return
        if result.error:
            raise RuntimeError(result.error)
        try:
            verdict = Verdict(result.final_message.strip())
        except ValueError as exc:
            raise ValueError("未能评阅答案．请重试．") from exc
        if verdict == Verdict.CORRECT:
            self._show_step(
                conversation,
                self._steps(conversation),
                Progress(progress.step + 1),
                "答对了．",
            )
        elif verdict == Verdict.QUESTION:
            self._tutor(
                conversation,
                messages,
                f"练习题：{step.question}\n学生消息：{text}",
                resume=step,
                steer=False,
            )
        else:
            feedback = (
                "思路正确，请补充依据．"
                if verdict == Verdict.PARTIAL
                else "还没有答到关键点．可以继续尝试或请求提示．"
            )
            self._say(
                conversation, feedback, question=step.question, show_question=False
            )

    @staticmethod
    def _steps(conversation: Conversation) -> list[Step]:
        try:
            return parse_steps(
                (conversation.directory / PRACTICE_NAME).read_text("utf-8")
            )
        except FileNotFoundError:
            return []

    def _current_step(
        self,
        conversation: Conversation,
        progress: Progress | None,
        steps: list[Step] | None = None,
    ) -> Step | None:
        if progress is None or progress.paused:
            return None
        if steps is None:
            steps = self._steps(conversation)
        return steps[progress.step] if progress.step < len(steps) else None

    def _show_step(
        self,
        conversation: Conversation,
        steps: list[Step],
        progress: Progress,
        message: str = "",
    ) -> None:
        if progress.step < len(steps):
            self._say(
                conversation,
                message,
                question=steps[progress.step].question,
                progress=progress,
            )
        else:
            text = "\n\n".join(filter(None, (message, "分步练习已完成．")))
            self._say(conversation, text, progress=progress)

    def _say(
        self,
        conversation: Conversation,
        text: str,
        *,
        question: str = "",
        prerequisite: bool = False,
        progress: Progress | None = None,
        show_question: bool = True,
    ) -> None:
        data: dict[str, Any] = {}
        if question:
            data["question"] = question
        if prerequisite:
            data["prerequisite"] = True
        if progress is not None:
            data["practice"] = asdict(progress)
        self.conversations.append(
            conversation.id,
            "assistant",
            "\n\n".join(filter(None, (text, question if show_question else ""))),
            data=data,
        )
