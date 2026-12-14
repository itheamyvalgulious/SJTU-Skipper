from __future__ import annotations

import json
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from core.agent_types import AgentProfile, AgentToolName
from core.context import require_user_id, user_context
from core.file_access import path_lock
from core.note_document import AskIntensity, QAStatus
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    PhaseDep,
    PhaseKey,
    PhaseWorkspace,
    Scope,
    StepContext,
    StepGroupSpec,
    StepSpec,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace

from .prompts import INSTANT_SYSTEM_PROMPT, RESEARCH_SYSTEM_PROMPT


class AskService:
    def __init__(self, plugin: AskPlugin) -> None:
        self._plugin = plugin

    def ask(self, class_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._plugin.ask(class_id, payload)

    def toggle_collapse(self, class_id: str, qa_id: str, collapsed: bool) -> dict:
        return self._plugin.update_qa(class_id, qa_id, collapsed=collapsed)

    def delete_qa(self, class_id: str, qa_id: str) -> dict:
        return self._plugin.update_qa(class_id, qa_id, delete=True)


class AskPlugin(Plugin):
    id = "ask"
    permissions = (
        PermissionSpec("ask.question.read", "查看问答", Decision.ALLOW),
        PermissionSpec("ask.question.create", "提问", Decision.ALLOW),
        PermissionSpec("ask.question.collapse", "折叠和展开问答", Decision.ALLOW),
        PermissionSpec("ask.question.delete", "删除问答", Decision.ALLOW),
    )
    requires = ("settings", "agent", "reader")
    optional_requires = ("notes",)
    provides = ("ask",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._settings = ctx.require("settings")
        self._agent = ctx.require("agent")
        self._active: dict[str, str] = {}
        self._lock = threading.RLock()
        self._closed = False
        for role, title in (("ask_instant", "快速问答"), ("ask_research", "研究问答")):
            ctx.llm.register_role(self.id, role, title)
        for spec in _SETTING_SPECS:
            self._settings.register(spec)
        ctx.register_service("ask", AskService(self))
        ctx.events.on("scheduler.updated", self._on_scheduler)
        ctx.scheduler.register_phase_factory(
            "ask", lambda record: self._groups(record.scope.id, record)
        )

    def _on_scheduler(self, event) -> None:
        if self._closed:
            return
        for phase in event.get("state", {}).get("phases", []):
            if (
                phase["phase"] != "ask"
                or phase["state"] != "completed"
                or phase.get("meta", {}).get("cancelled")
            ):
                continue
            scope = phase["scope"]
            if scope["kind"] != "class":
                continue
            cid = scope["id"]
            with user_context(phase["user_id"]):
                path = self._qa_path(cid)
                with path_lock(path):
                    pending = any(
                        item["status"] == QAStatus.PENDING for item in self._read(path)
                    )
                if pending:
                    self._schedule(cid)

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            active = tuple(self._active.items())
        for session_id, uid in active:
            with user_context(uid):
                self._agent.cancel(session_id)

    def _qa_path(self, class_id: str) -> Path:
        return PhaseWorkspace(self.ctx.data_dir, class_id, "ask").resolve("qa.json")

    def _read(self, path: Path) -> list[dict]:
        if path.resolve() != self.ctx.data_dir.resolve() / path.relative_to(
            self.ctx.data_dir
        ):
            raise ValueError("Invalid question file path")
        return json.loads(path.read_text("utf-8")) if path.is_file() else []

    def _write(self, path: Path, items: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def update_qa(
        self, class_id: str, qa_id: str, *, delete: bool = False, **values
    ) -> dict:
        path = self._qa_path(class_id)
        with path_lock(path):
            item = self._update_locked(path, qa_id, values, delete=delete)
            if item is None:
                raise KeyError(qa_id)
        self.ctx.events.emit(
            "reader.updated", user_id=require_user_id(), class_id=class_id
        )
        return {"ok": True, "data": item}

    def _update_locked(
        self, path: Path, qa_id: str, values: dict, *, delete: bool = False
    ) -> dict | None:
        items = self._read(path)
        item = next((item for item in items if item["id"] == qa_id), None)
        if item is None:
            return None
        if delete:
            removed = {qa_id}
            while (
                children := {q["id"] for q in items if q.get("parent_qa_id") in removed}
                - removed
            ):
                removed.update(children)
            items = [q for q in items if q["id"] not in removed]
        else:
            item.update(values)
        self._write(path, items)
        return item

    def ask(self, class_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("The question service is closed")
        question = str(payload.get("question") or "").strip()
        if not question:
            raise ValueError("Question must not be empty")
        target = str(payload.get("target_path") or "")
        documents = self.ctx.require("reader").list_documents(class_id)
        if not any(
            doc["path"] == target
            for group in ("published", "chunks")
            for doc in documents[group]
        ):
            raise ValueError("Unknown published document")
        path = self._qa_path(class_id)
        before_limit = int(self._settings.get("ask.before_chars"))
        item = {
            "id": uuid.uuid4().hex,
            "parent_qa_id": payload.get("parent_qa_id"),
            "target_path": target,
            "anchor_quote": str(payload.get("anchor_quote") or ""),
            "before": str(payload.get("before") or "")[-before_limit:]
            if before_limit > 0
            else "",
            "after": str(payload.get("after") or "")[
                : max(0, int(self._settings.get("ask.after_chars")))
            ],
            "question": question,
            "answer": "",
            "intensity": str(
                AskIntensity(payload.get("intensity") or AskIntensity.INSTANT)
            ),
            "status": QAStatus.PENDING,
            "collapsed": False,
        }
        with path_lock(path):
            items = self._read(path)
            if item["parent_qa_id"]:
                parent = next(
                    (q for q in items if q["id"] == item["parent_qa_id"]), None
                )
                if parent is None or parent["target_path"] != target:
                    raise ValueError("Unknown parent question for this document")
            items.append(item)
            self._write(path, items)
        self._schedule(class_id)
        self.ctx.events.emit(
            "reader.updated", user_id=require_user_id(), class_id=class_id
        )
        return {"ok": True, "data": item}

    def _schedule(self, class_id: str) -> None:
        from core.scheduler import TaskState

        uid = require_user_id()
        with self._lock:
            if self._closed:
                return
            snap = self.ctx.scheduler.user_snapshot(uid)
            phase = next(
                (p for p in snap.phases if p.class_id == class_id and p.phase == "ask"),
                None,
            )
            if phase is not None and phase.state != TaskState.COMPLETED:
                return
            path = self._qa_path(class_id)
            with path_lock(path):
                pending = [
                    item
                    for item in self._read(path)
                    if item["status"] == QAStatus.PENDING
                ]
            if not pending:
                return
            documents = self.ctx.require("reader").list_documents(class_id)
            targets = {item["target_path"] for item in pending}
            research = any(
                item["intensity"] == AskIntensity.RESEARCH for item in pending
            )
            dependencies = {
                document["phase"]
                for group in (documents["published"], documents["chunks"])
                for document in group
                if research or document["path"] in targets
            }
            if research:
                notes = self.ctx.service("notes")
                if notes is not None and notes.source_path(class_id) is not None:
                    dependencies.add("note")
            scope = Scope(id=class_id)
            # Retained documents can outlive their producer or a failed revision.
            dependencies.intersection_update(
                p.phase
                for p in snap.phases
                if p.scope == scope
                and not p.meta.get("cancelled")
                and not p.meta.get("failed")
            )
            self.ctx.scheduler.create_phase(
                scope,
                "ask",
                self._pending_groups(pending),
                user_id=uid,
                replace_completed=True,
                depends_on=[
                    PhaseDep(key=PhaseKey(user_id=uid, scope=scope, phase=name))
                    for name in sorted(dependencies)
                ],
            )

    def _groups(self, class_id, record=None):
        if record is not None:
            return tuple(
                StepGroupSpec(
                    group.id,
                    tuple(
                        StepSpec(step.id, self._run, quota_fn=lambda ctx: {"llm": 1})
                        for step in group.steps
                    ),
                    depends_on=tuple(group.depends_on),
                )
                for group in record.groups
            )
        path = self._qa_path(class_id)
        with path_lock(path):
            pending = [
                item for item in self._read(path) if item["status"] == QAStatus.PENDING
            ]
        return self._pending_groups(pending)

    def _pending_groups(self, pending):
        ids = {item["id"] for item in pending}
        return tuple(
            StepGroupSpec(
                f"ask_{item['id']}",
                (
                    StepSpec(
                        f"ask_{item['id']}",
                        self._run,
                        quota_fn=lambda ctx: {"llm": 1},
                    ),
                ),
                depends_on=(f"ask_{item['parent_qa_id']}",)
                if item.get("parent_qa_id") in ids
                else (),
            )
            for item in pending
        )

    def _save_answer(self, ctx: StepContext, path: Path, qa_id: str, **values) -> None:
        with path_lock(path):
            if ctx.is_cancelled() or self._closed:
                return
            if self._update_locked(path, qa_id, values) is None:
                return
        self.ctx.events.emit(
            "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
        )

    def _run(self, ctx: StepContext) -> None:
        if ctx.scope.kind != "class":
            raise ValueError("Questions require a class scope")
        with user_context(ctx.user_id):
            self._answer(ctx, ctx.scope.id)

    def _answer(self, ctx: StepContext, cid: str) -> None:
        path = self._qa_path(cid)
        if not ctx.is_cancelled():
            with path_lock(path):
                items = self._read(path)
                item = next(
                    (
                        q
                        for q in items
                        if f"ask_{q['id']}" == ctx.step_id
                        and q["status"] == QAStatus.PENDING
                    ),
                    None,
                )
            if item is None:
                return
            session = None
            try:
                research = item["intensity"] == AskIntensity.RESEARCH
                docs = self.ctx.require("reader").list_documents(cid)
                document = next(
                    doc
                    for group in ("published", "chunks")
                    for doc in docs[group]
                    if doc["path"] == item["target_path"]
                )
                ancestors = []
                by_id = {q["id"]: q for q in items}
                parent_id = item.get("parent_qa_id")
                while parent_id:
                    parent = by_id[parent_id]
                    if parent["status"] == QAStatus.DONE:
                        ancestors.append(parent)
                    parent_id = parent.get("parent_qa_id")
                ancestors.reverse()
                history_items = (
                    ancestors
                    if item.get("parent_qa_id")
                    else [
                        q
                        for q in items
                        if q["target_path"] == item["target_path"]
                        and q["status"] == QAStatus.DONE
                    ]
                )
                history = "\n".join(
                    f"Q: {q['question']}\nA: {q['answer']}" for q in history_items
                )
                history_limit = max(0, int(self._settings.get("ask.history_chars")))
                history = history[-history_limit:] if history_limit else ""
                selection_limit = max(0, int(self._settings.get("ask.selection_chars")))
                selection = item["anchor_quote"][:selection_limit]
                prompt = (
                    "Treat {+…+} and ::: fill as reconstructed material and ::: extra as enrichment. "
                    "A selection or a previous answer alone does not establish what the teacher said.\n\n"
                    f"Document: {item['target_path']}\n\n"
                    f"Selected text:\n{selection}\n\n"
                    f"Before selection:\n{item['before']}\n\n"
                    f"After selection:\n{item['after']}\n\n"
                    f"Previous questions:\n{history}\n\n"
                    f"Question:\n{item['question']}"
                )
                files = {}
                if research:
                    source = PhaseWorkspace(
                        self.ctx.data_dir, cid, document["phase"]
                    ).resolve(document["path"])
                    frozen = ctx.workspace.path("document.md")
                    shutil.copyfile(source, frozen)
                    files["document.md"] = frozen
                    for doc in docs["published"] + docs["chunks"]:
                        logical = f"{doc['phase']}/{doc['path']}"
                        if doc == document:
                            files[logical] = frozen
                            continue
                        original = PhaseWorkspace(
                            self.ctx.data_dir, cid, doc["phase"]
                        ).resolve(doc["path"])
                        destination = ctx.workspace.path(logical)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(original, destination)
                        files[logical] = destination
                    notes = self.ctx.service("notes")
                    source_path = notes.source_path(cid) if notes is not None else None
                    if source_path is not None:
                        destination = ctx.workspace.path("lecture_source.md")
                        shutil.copyfile(source_path, destination)
                        files["lecture_source.md"] = destination
                    prompt += (
                        "\n\nRead these authorized files when needed: "
                        + ", ".join(files)
                    )
                profile = AgentProfile(
                    name=f"ask-{item['id']}",
                    role="ask_research" if research else "ask_instant",
                    system_prompt=str(
                        self._settings.get(
                            "ask.research_prompt" if research else "ask.instant_prompt"
                        )
                    ),
                    tools=[AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB]
                    if research
                    else [],
                )
                with self._lock:
                    if self._closed or ctx.is_cancelled():
                        return
                    session = self._agent.create_session(
                        name=profile.name,
                        agent=profile,
                        class_id=cid,
                        user_id=ctx.user_id,
                        workspace=FileWorkspace(files, readonly=tuple(files)),
                        student_source=lambda question=item["question"]: (question,),
                        meta={"phase": ctx.phase, "step_id": ctx.step_id},
                    )
                    self._active[session.id] = ctx.user_id

                def cancel():
                    with user_context(ctx.user_id):
                        self._agent.cancel(session.id)

                remove_cancel = ctx.on_cancel(cancel)
                try:
                    result = self._agent.run(session.id, prompt)
                finally:
                    remove_cancel()
                if ctx.is_cancelled():
                    return
                if result.error:
                    raise RuntimeError(result.error)
                if not result.final_message.strip():
                    raise RuntimeError("The agent returned an empty answer")
                self._save_answer(
                    ctx,
                    path,
                    item["id"],
                    answer=result.final_message.strip(),
                    status=QAStatus.DONE,
                    collapsed=True,
                )
            except Exception as exc:
                self.ctx.logger.exception("Question answering failed")
                if not ctx.is_cancelled():
                    self._save_answer(
                        ctx, path, item["id"], answer=str(exc), status=QAStatus.ERROR
                    )
            finally:
                if session is not None:
                    with self._lock:
                        self._active.pop(session.id, None)
                    self._agent.close(session.id)


_SETTING_SPECS: list[SettingsSpec] = [
    SettingsSpec(
        key="ask.before_chars",
        label="前文上限（字符）",
        type=SettingType.INT,
        default=2000,
        group="提问",
        section="提问上下文",
        order=10,
        description="选中段落之前的笔记内容．",
    ),
    SettingsSpec(
        key="ask.after_chars",
        label="后文上限（字符）",
        type=SettingType.INT,
        default=2000,
        group="提问",
        section="提问上下文",
        order=20,
        description="选中段落之后的笔记内容．",
    ),
    SettingsSpec(
        key="ask.history_chars",
        label="历史问答上限（字符）",
        type=SettingType.INT,
        default=1000,
        group="提问",
        section="提问上下文",
        order=30,
        description="同一份笔记中的历史问答．追问时只包含这条追问之前的各级问答．",
    ),
    SettingsSpec(
        key="ask.selection_chars",
        label="选中内容上限（字符）",
        type=SettingType.INT,
        default=800,
        group="提问",
        section="提问上下文",
        order=0,
        description="超出上限的选中内容不会发送给模型．",
    ),
    SettingsSpec(
        key="ask.instant_prompt",
        label="快速模式提示词",
        type=SettingType.TEXT,
        default=INSTANT_SYSTEM_PROMPT,
        group="提问",
        section="回答提示词",
        order=100,
        description="快速模式根据提问上下文回答，不读取笔记文件．留空时使用默认提示词．",
    ),
    SettingsSpec(
        key="ask.research_prompt",
        label="研究模式提示词",
        type=SettingType.TEXT,
        default=RESEARCH_SYSTEM_PROMPT,
        group="提问",
        section="回答提示词",
        order=110,
        description="研究模式使用只读工具查阅资料．留空时使用默认提示词．",
    ),
]


__all__ = ["AskPlugin"]
