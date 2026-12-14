from __future__ import annotations

import json
import threading
from typing import Any, TypedDict

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.context import require_user_id
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext

from .store import Operation, Preference, PreferenceStore, Scope

ROLE_SCOPES = {
    "ask_instant": Scope.ASK,
    "ask_research": Scope.ASK,
    "note_chunk": Scope.NOTES,
    "note_writer": Scope.NOTES,
    "note_assistant": Scope.NOTES,
    "note_review": Scope.NOTES,
    "semester_writer": Scope.NOTES,
    "semester_review": Scope.NOTES,
}


class PreferenceValue(TypedDict):
    text: str
    scopes: list[str]


class PreferenceItem(PreferenceValue):
    id: str


class PreferenceSuggestion(TypedDict):
    id: str
    before: PreferenceValue | None
    after: PreferenceValue | None


class PreferenceList(TypedDict):
    confirmed: list[PreferenceItem]
    pending: list[PreferenceSuggestion]


class PreferenceService:
    def __init__(self, plugin: PreferencePlugin) -> None:
        self._plugin = plugin

    def list_all(self) -> PreferenceList:
        confirmed, pending = self._plugin.store.snapshot()

        def value(item: Preference | None) -> PreferenceValue | None:
            return (
                {"text": item.text, "scopes": sorted(item.scopes)}
                if item is not None
                else None
            )

        return {
            "confirmed": [
                {"id": key, "text": item.text, "scopes": sorted(item.scopes)}
                for key, item in confirmed
            ],
            "pending": [
                {
                    "id": item.id,
                    "before": value(item.before),
                    "after": value(item.after),
                }
                for item in pending
            ],
        }

    def create(self, *, text: str, scope: str) -> dict[str, bool]:
        self._plugin.store.save(Preference(text, frozenset({Scope(scope)})))
        return {"ok": True}

    def resolve(self, pref_id: str, accept: bool) -> dict[str, bool]:
        self._plugin.store.resolve(
            pref_id,
            accept=accept,
            allow_delete=self._plugin.ctx.can("preference.entry.delete"),
        )
        return {"ok": True}

    def delete(self, pref_id: str) -> dict[str, bool]:
        self._plugin.store.remove(pref_id)
        return {"ok": True}


class PreferencePlugin(Plugin):
    id = "preference"
    permissions = (
        PermissionSpec("preference.entry.read", "查看偏好", Decision.ALLOW),
        PermissionSpec("preference.entry.write", "修改偏好", Decision.ALLOW),
        PermissionSpec("preference.entry.delete", "删除偏好", Decision.ALLOW),
    )
    requires = ("agent",)
    optional_requires = ("ask", "notes", "semester")
    provides = ("preference",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._stores_lock = threading.RLock()
        self._stores: dict[str, PreferenceStore] = {}
        ctx.register_service("preference", PreferenceService(self))
        agent = ctx.require("agent")
        registered = {item["id"] for item in agent.list_roles()}
        context_roles = tuple(role for role in ROLE_SCOPES if role in registered)
        if context_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="context", roles=context_roles, context=self._context
                ),
            )
        proposal_roles = tuple(
            role for role in ("ask_instant", "ask_research") if role in registered
        )
        if proposal_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="suggest", roles=proposal_roles, tools=(self._tool(),)
                ),
            )

    @property
    def store(self) -> PreferenceStore:
        uid = require_user_id()
        with self._stores_lock:
            existing = self._stores.get(uid)
            if existing is None:
                existing = PreferenceStore(
                    self.ctx.user_dir(uid) / "preference" / "preferences.sqlite3"
                )
                self._stores[uid] = existing
            return existing

    def teardown(self) -> None:
        with self._stores_lock:
            stores, self._stores = self._stores, {}
        for store in stores.values():
            store.close()

    def _context(self, role: str) -> str:
        scope = ROLE_SCOPES[role]
        items = [
            {"id": key, "text": preference.text}
            for key, preference in self.store.items()
            if scope in preference.scopes
        ]
        if not items:
            return ""
        return "## 已确认偏好\n本次明确要求优先．\n" + json.dumps(
            items, ensure_ascii=False
        )

    def _tool(self) -> AgentExtensionTool:
        parameters = {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": list(Operation)},
                "id": {"type": "string"},
                "text": {"type": "string"},
                "scopes": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(Scope)},
                    "minItems": 1,
                },
            },
            "required": ["op"],
            "additionalProperties": False,
        }
        return AgentExtensionTool(
            name="propose_preference",
            label="建议修改偏好",
            description=(
                "用户明确表达长期偏好时，可提出新增、替换或删除建议．"
                "新增和替换必须给出完整正文和全部适用范围：ask 为问答，notes 为笔记．"
                "替换和删除必须引用已确认偏好中的 ID．"
                "建议在用户接受后生效．"
            ),
            parameters=parameters,
            handler=self._propose,
        )

    def _propose(self, context: dict[str, Any]) -> dict[str, Any]:
        values = context["parameters"]
        try:
            try:
                op = Operation(values.get("op"))
            except ValueError:
                raise ValueError("请选择新增、替换或删除．") from None
            after = None
            if op is not Operation.REMOVE:
                text, scopes = values.get("text"), values.get("scopes")
                if not isinstance(text, str) or not isinstance(scopes, list):
                    raise ValueError("请提供偏好正文和适用范围．")
                try:
                    selected = frozenset(map(Scope, scopes))
                except ValueError:
                    raise ValueError("请选择问答或笔记．") from None
                after = Preference(text, selected)
            target = values.get("id", "")
            if op is not Operation.ADD and (not isinstance(target, str) or not target):
                raise ValueError("请提供已确认偏好的 ID．")
            suggestion = self.store.propose(
                op, after, target=target, visible_scope=ROLE_SCOPES[context["role"]]
            )
        except ValueError as exc:
            return {
                "content": [{"type": "text", "text": str(exc)}],
                "details": {},
                "isError": True,
            }
        return {
            "content": [],
            "details": {"id": suggestion},
        }
