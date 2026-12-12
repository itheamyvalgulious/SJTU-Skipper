from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from core.agent_extensions import AgentExtension, AgentExtensionRegistry
from core.agent_types import (
    AgentEvent,
    AgentEventType,
    AgentProfile,
    AgentRole,
    AgentRunResult,
    AgentSessionInfo,
    AgentTool,
    AgentToolName,
    ExecutionBlockKind,
    ExecutionBlockStatus,
    ExecutionStatus,
    FinishReason,
    IPCMethod,
    RuntimeFrameType,
)
from core.context import require_user_id, user_context
from core.file_access import publication_lock
from core.plugin import Plugin, PluginContext
from core.workspace import FileWorkspace

from .session import AgentSession


class AgentService:
    """Keep UI metadata while the SDK owns conversations and tools."""

    def __init__(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._runtime = ctx.require("llm")
        self._sessions: dict[str, AgentSession] = {}
        self._agents: dict[str, AgentProfile] = {}
        self._lock = threading.RLock()
        self._extensions = AgentExtensionRegistry(self._runtime.list_roles)
        self._callbacks_ready = False
        # Keyed by (user_id, scope_kind, scope_id, phase, step_id)
        self._logs: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}

    def get_log(
        self,
        class_id: str,
        phase: str,
        step_id: str,
        *,
        scope_kind: str = "class",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        uid = user_id or require_user_id()
        key = (uid, scope_kind, class_id, phase, step_id)
        with self._lock:
            log = self._logs.get(key)
            if log is None:
                raise KeyError("Agent log not found")
            return copy.deepcopy(log)

    def send_message(
        self,
        class_id: str,
        phase: str,
        step_id: str,
        message: str,
        *,
        scope_kind: str = "class",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        log = self.get_log(
            class_id, phase, step_id, scope_kind=scope_kind, user_id=user_id
        )
        if not log["can_message"]:
            raise RuntimeError("The agent does not accept messages")
        result = self.message(log["agent_session_id"], message)
        if not result["accepted"]:
            raise RuntimeError(result.get("reason", "The agent rejected the message"))
        return result

    def _step_log(self, session: AgentSession, event_type, data):
        phase, step_id = session.meta.get("phase"), session.meta.get("step_id")
        if session.class_id is None or not phase or not step_id:
            return
        key = (
            session.user_id,
            session.scope_kind,
            session.class_id,
            phase,
            step_id,
        )
        with self._lock:
            log = self._logs.get(key)
            if (
                self._sessions.get(session.id) is not session
                or log is None
                or log["agent_session_id"] != session.id
            ):
                return
            if event_type == AgentEventType.RUN_STARTED:
                log.update(state="running", can_message=False)
            elif event_type == AgentEventType.RUN_READY:
                log["can_message"] = True
            elif event_type == AgentEventType.RUN_FINISHED:
                log.update(state="completed", can_message=False)
            reviewer = event_type == AgentEventType.REVIEWER
            agent_id = session.id + ("-review" if reviewer else "")
            agent = log["agents"].setdefault(
                agent_id,
                {
                    "id": agent_id,
                    "name": session.name,
                    "role": "reviewer" if reviewer else session.role,
                    "blocks": [],
                    "metrics": {},
                },
            )
            if "metrics" in data:
                agent["metrics"].update(data["metrics"])
            block = data.get("block")
            if block:
                existing = next(
                    (
                        i
                        for i, item in enumerate(agent["blocks"])
                        if item["id"] == block["id"]
                    ),
                    None,
                )
                if existing is None:
                    agent["blocks"].append(dict(block))
                else:
                    agent["blocks"][existing] = dict(block)
        self._ctx.events.emit(
            "agent.log.updated",
            user_id=session.user_id,
            scope_kind=session.scope_kind,
            class_id=session.class_id,
            phase=phase,
            step_id=step_id,
        )

    def list_roles(self) -> list[dict[str, Any]]:
        return self._runtime.list_roles()

    def supports_callbacks(self) -> bool:
        return callable(getattr(self._runtime, "set_callback_handler", None))

    def register_extension(self, owner: str, extension: AgentExtension) -> None:
        self._extensions.register(owner, extension)

    def unregister_extensions(self, owner: str) -> None:
        self._extensions.unregister(owner)

    def _prepare_extensions(self, session: AgentSession) -> None:
        review = session.meta.get("review")
        reviewer_role = review["role"] if review else AgentRole.DEFAULT
        session.extensions, session.reviewer_extensions = self._extensions.snapshots(
            session.role, reviewer_role
        )
        unknown = (
            set(session.tools) - set(AgentToolName) - set(session.extensions.tools)
        )
        if unknown:
            raise ValueError(f"Undeclared tools: {', '.join(sorted(unknown))}")
        if len(set(session.tools)) != len(session.tools):
            raise ValueError("Session tool names must be unique")
        callbacks = session.extensions.needs_callbacks or (
            bool(session.meta.get("review"))
            and session.reviewer_extensions.needs_callbacks
        )
        if callbacks:
            with self._lock:
                if not self._callbacks_ready:
                    install = getattr(self._runtime, "set_callback_handler", None)
                    if not callable(install):
                        raise RuntimeError(
                            "Agent extensions require runtime callback support"
                        )
                    install(self._extension_callback)
                    self._callbacks_ready = True

    @staticmethod
    def _extension_payload(session: AgentSession) -> dict[str, Any]:
        payload = session.extensions.payload()
        payload["reviewer"] = session.reviewer_extensions.payload()
        return payload

    def _extension_callback(self, request: dict[str, Any]) -> Any:
        session_id = request["session_id"]
        role = request["role"]
        with self._lock:
            session = self._sessions.get(session_id)
            reviewer = False
            if session is None and session_id.endswith("-review"):
                session = self._sessions.get(session_id[:-7])
                reviewer = True
            if session is None:
                raise KeyError(f"Extension callback session is not live: {session_id}")
            snapshot = session.reviewer_extensions if reviewer else session.extensions
            if reviewer and not session.meta.get("review"):
                raise PermissionError("Session does not have a reviewer")
            if role != snapshot.role:
                raise PermissionError(f"Extension callback role does not match: {role}")

        with user_context(session.user_id):
            arguments = request["arguments"]
            if request["kind"] == "context":
                if request["name"] != "context" or not snapshot.has_context:
                    raise KeyError(
                        f"Extension context is not declared for role {role}"
                    )
                return snapshot.context()
            workspace = dict(arguments["workspace"])
            if set(workspace) - set(session.workspace.names):
                raise PermissionError(
                    "Extension callback contains unauthorized workspace files"
                )
            context: dict[str, Any] = {
                "session_id": session_id,
                "role": role,
                "workspace": workspace,
            }
            if session.class_id is not None:
                context["class_id"] = session.class_id
            if session.scope_kind != "class":
                context["scope_kind"] = session.scope_kind
            name = request["name"]
            if request["kind"] == "tool":
                tool = snapshot.tools.get(name)
                if tool is None:
                    raise KeyError(
                        f"Extension tool is not declared for role {role}: {name}"
                    )
                context["parameters"] = arguments["parameters"]
                if tool.needs_student_source and session.student_source is not None:
                    context["student_source"] = session.student_source
                return tool.handler(context)
            if request["kind"] == "completion_hook":
                hook = snapshot.hooks.get(name)
                if hook is None:
                    raise KeyError(
                        f"Completion hook is not declared for role {role}: {name}"
                    )
                context["text"] = arguments["text"]
                context["tool_calls"] = arguments["tool_calls"]
                if reviewer:
                    context["review_targets"] = tuple(
                        session.meta["review"]["targets"]
                    )
                result = hook.handler(context)
                if result is not None and (
                    not isinstance(result, dict)
                    or set(result) != {"continue"}
                    or not isinstance(result["continue"], str)
                    or not result["continue"].strip()
                ):
                    raise TypeError(
                        "Completion hook must return None or {'continue': non-empty str}"
                    )
                return result
            raise ValueError(
                f"Unknown extension callback kind: {request['kind']}"
            )

    def register_agent(self, profile: AgentProfile) -> None:
        if not profile.name:
            raise ValueError("Agent profile needs a name")
        with self._lock:
            self._agents[profile.name] = profile

    def create_session(
        self,
        name: str,
        *,
        agent: str | AgentProfile | None = None,
        role: str | None = None,
        system_prompt: str | None = None,
        files: Mapping[str, str | Path] | FileWorkspace | None = None,
        workspace: FileWorkspace | None = None,
        tools: list[str | AgentTool] | None = None,
        compaction: Mapping[str, Any] | None = None,
        meta: Mapping[str, Any] | None = None,
        student_source: Callable[[], Sequence[str]] | None = None,
        class_id: str | None = None,
        scope_kind: str = "class",
        user_id: str | None = None,
    ) -> AgentSessionInfo:
        uid = user_id or require_user_id()
        if isinstance(agent, str):
            with self._lock:
                profile = self._agents.get(agent)
            if profile is None:
                raise KeyError(f"Agent profile {agent!r} is not registered")
        else:
            profile = agent
        if workspace is not None:
            ws = workspace.copy()
        elif isinstance(files, FileWorkspace):
            ws = files.copy()
        else:
            ws = FileWorkspace(files)
        declarations = (
            tools
            if tools is not None
            else (profile.tools if profile else list(AgentToolName))
        )
        names = tuple(
            str(item.name if isinstance(item, AgentTool) else item)
            for item in declarations
        )
        prompt = (
            system_prompt
            if system_prompt is not None
            else (profile.system_prompt if profile else "")
        )
        session = AgentSession(
            name=name,
            agent=profile.name if profile else "",
            role=(
                role
                if role is not None
                else (profile.role if profile else AgentRole.DEFAULT)
            ),
            system_prompt=prompt,
            workspace=ws,
            tools=names,
            compaction=dict(compaction or {}),
            meta=dict(meta or {}),
            student_source=student_source,
            class_id=class_id,
            scope_kind=scope_kind,
            user_id=uid,
        )
        self._prepare_extensions(session)
        with self._lock:
            self._sessions[session.id] = session
            phase, step_id = session.meta.get("phase"), session.meta.get("step_id")
            if session.class_id is not None and phase and step_id:
                self._logs[
                    (
                        session.user_id,
                        session.scope_kind,
                        session.class_id,
                        phase,
                        step_id,
                    )
                ] = {
                    "step_id": step_id,
                    "state": "running",
                    "agent_session_id": session.id,
                    "can_message": False,
                    "agents": {},
                }
        try:
            self._create_runtime_session(session)
        except BaseException:
            self._remove_session(session)
            raise
        return session.to_info()

    def compact(self, session_id: str) -> dict[str, Any]:
        if not session_id:
            return {"ok": False, "reason": "session is required"}
        if self._session(session_id) is None:
            return {"ok": False, "reason": "agent session is not live"}
        try:
            result = self._runtime.call(IPCMethod.COMPACT, session_id=session_id)
            return result if isinstance(result, dict) else {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": str(exc)}

    def message(self, session_id: str, message: str) -> dict[str, Any]:
        if not session_id or not message.strip():
            return {
                "accepted": False,
                "reason": "A session and a non-empty message are required",
            }
        session = self._session(session_id)
        if session is not None and session.cancelled.is_set():
            return {"accepted": False, "reason": "Agent session is closing"}
        try:
            result = self._runtime.call(
                IPCMethod.MESSAGE, session_id=session_id, message=message
            )
            if not isinstance(result, dict) or not isinstance(
                result.get("accepted"), bool
            ):
                raise TypeError("Agent runtime returned no message admission result")
            return result
        except Exception as exc:
            logging.getLogger(__name__).exception("Agent message admission failed")
            return {"accepted": False, "reason": str(exc)}

    def _create_runtime_session(self, session: AgentSession) -> None:
        with user_context(session.user_id):
            result = self._runtime.call(
                IPCMethod.CREATE_SESSION,
                id=session.id,
                role=session.role,
                prompt=session.system_prompt,
                files={
                    name: str(path)
                    for name, path in session.workspace.to_dict().items()
                },
                readonly=list(session.workspace.readonly),
                tools=list(session.tools),
                compaction=dict(session.compaction),
                extensions=self._extension_payload(session),
                meta=session.meta,
                user_id=session.user_id,
                **({"class_id": session.class_id} if session.class_id is not None else {}),
            )
        session.model = str(result.get("model", ""))
        session.runtime_ready = True

    def get_session(self, session_id: str) -> AgentSessionInfo | None:
        session = self._session(session_id)
        return None if session is None else session.to_info()

    def session_workspace(self, session_id: str) -> FileWorkspace | None:
        session = self._session(session_id)
        return None if session is None else session.workspace.copy()

    def _session(self, session_id: str) -> AgentSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def _remove_session(self, session: AgentSession) -> None:
        key = (
            session.user_id,
            session.scope_kind,
            session.class_id,
            session.meta.get("phase"),
            session.meta.get("step_id"),
        )
        with self._lock:
            self._sessions.pop(session.id, None)
            if key[2] is None or key[3] is None or key[4] is None:
                return
            log_key = (key[0], key[1], str(key[2]), str(key[3]), str(key[4]))
            log = self._logs.get(log_key)
            if log is not None and log["agent_session_id"] == session.id:
                del self._logs[log_key]
            else:
                return
        self._ctx.events.emit(
            "agent.log.updated",
            user_id=session.user_id,
            scope_kind=session.scope_kind,
            class_id=key[2],
            phase=key[3],
            step_id=key[4],
        )

    def _require_session(self, session_id: str) -> AgentSession:
        session = self._session(session_id)
        if session is None:
            raise KeyError(f"Session {session_id!r} not found")
        return session

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return [session.to_dict() for session in self._sessions.values()]

    def cancel(self, session_id: str) -> None:
        session = self._require_session(session_id)
        session.cancelled.set()
        self._runtime.cancel(session_id)

    def close(self, session_id: str) -> None:
        session = self._session(session_id)
        if session is None:
            return
        try:
            self.cancel(session_id)
        finally:
            try:
                with session.lock:
                    self._runtime.call(IPCMethod.CLOSE_SESSION, session_id=session_id)
            finally:
                self._remove_session(session)

    def run(
        self,
        session_id: str,
        user_input: str,
        *,
        on_event: Callable[[AgentEvent], None] | None = None,
        write_guard: Callable[[Path], AbstractContextManager] | None = None,
        follow_ups: tuple[str, ...] | list[str] = (),
    ) -> AgentRunResult:
        session = self._require_session(session_id)
        if not session.lock.acquire(blocking=False):
            return AgentRunResult(
                session_id=session_id, error="Session is already running"
            )
        result = AgentRunResult(session_id=session_id)
        calls = 0
        quota = self._ctx.service("quota")
        manual_quota = quota is not None and not getattr(self._runtime, "_handles_quota", False)
        if manual_quota:
            quota.precheck_llm(user_id=session.user_id)
        try:
            with user_context(session.user_id):
                if session.cancelled.is_set():
                    raise RuntimeError("Agent run cancelled")
                if not session.runtime_ready:
                    self._create_runtime_session(session)
                session.step = 0
                self._emit(AgentEventType.RUN_STARTED, session, 0, on_event)
                completed = False
                for frame in self._runtime.stream(
                    IPCMethod.RUN,
                    session_id=session_id,
                    instruction=user_input,
                    **({"follow_ups": list(follow_ups)} if follow_ups else {}),
                ):
                    if frame.get("type") == RuntimeFrameType.RESULT:
                        values = frame.get("result") or {}
                        result = AgentRunResult(
                            session_id=session_id,
                            final_message=str(values.get("final_message") or ""),
                            steps=int(values.get("steps") or 0),
                            error=values.get("error"),
                            total_tokens=int(values.get("total_tokens") or 0),
                            input_tokens=int(values.get("input_tokens") or 0),
                            output_tokens=int(values.get("output_tokens") or 0),
                            cache_read_tokens=int(values.get("cache_read_tokens") or 0),
                            cache_miss_tokens=int(values.get("cache_miss_tokens") or 0),
                            tool_calls_made=calls,
                            finish_reason=FinishReason(
                                values.get("finish_reason") or FinishReason.STOP
                            ),
                            review_passed=values.get("review_passed") is True,
                        )
                        session.step = result.steps
                        completed = True
                        if manual_quota and not result.error:
                            quota.charge_llm_usage(
                                user_id=session.user_id,
                                input_tokens=result.input_tokens,
                                output_tokens=result.output_tokens,
                                total_tokens=result.total_tokens,
                                reason=f"agent_run:{session.role}",
                                ref_key=session_id,
                            )
                        continue
                    if session.cancelled.is_set():
                        continue
                    if frame.get("type") != RuntimeFrameType.EVENT:
                        continue
                    name = AgentEventType(frame["name"])
                    data = dict(frame.get("data") or {})
                    if name == AgentEventType.EXECUTION:
                        self._decode_execution(data)
                    elif name == AgentEventType.REVIEWER:
                        if "finished" in data:
                            if not isinstance(data["finished"], bool):
                                raise ValueError(
                                    "Reviewer finished flag must be a boolean"
                                )
                        else:
                            data["event"] = AgentEventType(data["event"])
                            if data["event"] == AgentEventType.EXECUTION:
                                self._decode_execution(data)
                    event_step = data.pop("step", None)
                    step = 0 if event_step is None else int(event_step)
                    if name != AgentEventType.REVIEWER and event_step is not None:
                        session.step = step
                    data.pop("session_id", None)
                    if name == AgentEventType.EXECUTION:
                        model = (data.get("metrics") or {}).get("model")
                        if model is not None:
                            session.model = str(model)
                    elif name == AgentEventType.TOOL_CALL:
                        calls += 1
                    elif name == AgentEventType.FILE:
                        logical = str(data.get("file") or "")
                        if logical not in session.workspace:
                            raise PermissionError(
                                f"Runtime changed an unauthorized file: {logical}"
                            )
                        path = session.workspace.path(logical)
                        guard = (
                            write_guard(path)
                            if write_guard
                            else publication_lock(path.parent)
                        )
                        with guard:
                            if (
                                "previous" in data
                                and path.read_text(encoding="utf-8") != data["previous"]
                            ):
                                raise RuntimeError(
                                    f"Document changed outside this session: {logical}"
                                )
                            session.workspace.write(logical, str(data["content"]))
                    self._emit(name, session, step, on_event, **data)
                if not completed:
                    raise RuntimeError("Agent runtime ended without a result")
                if session.cancelled.is_set():
                    result.error = "Agent run cancelled"
        except Exception as exc:
            logging.getLogger(__name__).exception("Agent run failed for %s", session_id)
            try:
                self._runtime.cancel(session_id)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Agent cancellation failed for %s", session_id
                )
            session.runtime_ready = False
            result.error = str(exc)
        finally:
            try:
                with user_context(session.user_id):
                    if result.error:
                        self._emit(
                            AgentEventType.ERROR,
                            session,
                            result.steps,
                            on_event,
                            error=result.error,
                        )
                    self._emit(
                        AgentEventType.RUN_FINISHED,
                        session,
                        result.steps,
                        on_event,
                        content=result.final_message,
                        error=result.error,
                    )
            finally:
                session.lock.release()
        return result

    @staticmethod
    def _decode_execution(data):
        metrics = data.get("metrics") or {}
        if "status" in metrics:
            metrics["status"] = ExecutionStatus(metrics["status"])
        if block := data.get("block"):
            block["kind"] = ExecutionBlockKind(block["kind"])
            block["status"] = ExecutionBlockStatus(block["status"])

    def _emit(self, event_type, session: AgentSession, step, on_event, **data):
        self._step_log(session, event_type, data)
        self._ctx.events.emit(
            event_type,
            user_id=session.user_id,
            session_id=session.id,
            step=step,
            **data,
        )
        if on_event is not None:
            on_event(
                AgentEvent(type=event_type, session_id=session.id, step=step, data=data)
            )


class AgentPlugin(Plugin):
    id = "agent"
    requires = ("llm",)
    provides = ("agent",)

    def __init__(self) -> None:
        self.ctx: PluginContext | None = None
        self.service: AgentService | None = None

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.service = AgentService(ctx)
        ctx.register_service("agent", self.service)

        ctx.meta.register(
            "agent",
            lambda: {
                "sessions": len(self.service.list_sessions()),
            },
            plugin_id=self.id,
        )

        for evt_name, evt_desc in [
            (AgentEventType.RUN_STARTED, "Agent run started"),
            (AgentEventType.RUN_READY, "Agent run accepts messages"),
            (AgentEventType.DELTA, "Streaming text delta"),
            (AgentEventType.REASONING, "Streaming reasoning delta"),
            (AgentEventType.MESSAGE, "Assistant message received"),
            (AgentEventType.TOOL_CALL, "Tool call issued"),
            (AgentEventType.TOOL_RESULT, "Tool result received"),
            (AgentEventType.FILE, "Authorized file changed"),
            (AgentEventType.RUN_FINISHED, "Agent run finished"),
            (AgentEventType.ERROR, "Agent error"),
        ]:
            ctx.events.define(evt_name, evt_desc)

    def teardown(self) -> None:
        ctx = self.ctx
        if self.service is not None:
            for item in self.service.list_sessions():
                try:
                    self.service.close(item["id"])
                except Exception:
                    if ctx is not None:
                        ctx.logger.exception(
                            "Failed to close agent session %s", item["id"]
                        )
            with self.service._lock:
                self.service._logs.clear()
        self.service = None
        self.ctx = None
