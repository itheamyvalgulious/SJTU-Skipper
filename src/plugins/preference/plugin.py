from __future__ import annotations

import json
from functools import partial
from typing import Any

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.plugin import Plugin, PluginContext
from core.ui import BlockType, FormInputType, Side

from .store import Operation, Preference, PreferenceStore, Scope

SCOPE_LABELS = {Scope.ASK: "问答", Scope.NOTES: "笔记", Scope.TEACHING: "教学"}
ROLE_SCOPES = {
    "ask_instant": Scope.ASK,
    "ask_research": Scope.ASK,
    "note_chunk": Scope.NOTES,
    "note_writer": Scope.NOTES,
    "note_review": Scope.NOTES,
    "teaching": Scope.TEACHING,
    "teaching_plan": Scope.TEACHING,
    "teaching_review": Scope.TEACHING,
}
PROPOSAL_ROLES = ("ask_instant", "ask_research", "teaching")


class PreferencePlugin(Plugin):
    id = "preference"
    action_namespace = id
    requires = ("agent",)
    optional_requires = ("ask", "notes", "teaching")

    def setup(self, ctx: PluginContext) -> None:
        self.store = PreferenceStore(
            ctx.data_dir / "preference" / "preferences.sqlite3"
        )
        self.ui = ctx.ui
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
        proposal_roles = tuple(role for role in PROPOSAL_ROLES if role in registered)
        if proposal_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="suggest", roles=proposal_roles, tools=(self._tool(),)
                ),
            )
        for name, action in (
            ("remove", self.store.remove),
            ("accept", partial(self.store.resolve, accept=True)),
            ("reject", partial(self.store.resolve, accept=False)),
        ):
            self.ui.register_action(f"preference.{name}", partial(self._apply, action))
        self.ui.register_action("preference.save", self._save)
        self.ui.add_tab(Side.RIGHT, self.id, "偏好", order=16)
        self.ui.add_toolbox_item(self.id, "preference.panel", "", render=self._render)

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
                "新增和替换必须给出完整正文和全部适用范围：ask 为问答，notes 为笔记，teaching 为教学．"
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
                    raise ValueError("请选择问答、笔记或教学．") from None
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
        self.ui.refresh("preference")
        return {
            "content": [{"type": "text", "text": "已提交偏好建议，等待确认．"}],
            "details": {"id": suggestion},
        }

    def _save(self, payload):
        def save(key):
            text = payload.get("text")
            scopes = frozenset(scope for scope in Scope if payload.get(scope) is True)
            self.store.save(
                Preference(text if isinstance(text, str) else "", scopes), key
            )

        return self._apply(save, payload)

    def _apply(self, action, payload):
        try:
            action(str(payload.get("id") or ""))
        except ValueError as exc:
            return {"ok": False, "message": str(exc), "refresh": False}
        return {"ok": True}

    @staticmethod
    def _form(key: str, value: Preference | None) -> dict:
        return {
            "type": BlockType.FORM,
            "id": f"preference.edit:{key}",
            "fields": [
                {"name": "id", "value": key, "hidden": True},
                {
                    "name": "text",
                    "label": "偏好正文",
                    "input": FormInputType.TEXTAREA,
                    "value": value.text if value else "",
                },
                *(
                    {
                        "name": scope,
                        "label": label,
                        "input": FormInputType.CHECKBOX,
                        "section": "适用范围",
                        "value": value is not None and scope in value.scopes,
                    }
                    for scope, label in SCOPE_LABELS.items()
                ),
            ],
            "submit": {
                "label": "保存偏好" if key else "添加偏好",
                "action": "preference.save",
                "class": "btn-solid theme-primary btn-sm"
                if key
                else "btn-solid theme-primary",
            },
        }

    @staticmethod
    def _summary(value: Preference) -> str:
        labels = "、".join(
            label for scope, label in SCOPE_LABELS.items() if scope in value.scopes
        )
        return f"{labels}：{value.text}"

    def _render(self) -> list[dict]:
        blocks = []
        for suggestion in self.store.suggestions():
            key = suggestion.id
            before, after = suggestion.before, suggestion.after
            if before:
                blocks.append(
                    {
                        "type": BlockType.TEXT,
                        "id": f"before:{key}",
                        "text": f"原偏好：{self._summary(before)}",
                    }
                )
            if after:
                blocks.append(
                    {
                        "type": BlockType.TEXT,
                        "id": f"after:{key}",
                        "text": f"建议偏好：{self._summary(after)}",
                    }
                )
            blocks.append(
                {
                    "type": BlockType.BUTTONS,
                    "id": f"suggestion:{key}",
                    "buttons": [
                        {
                            "label": "接受建议" if after else "确认删除",
                            "action": "preference.accept",
                            "value": {"id": key},
                            "class": "btn-solid theme-primary btn-sm"
                            if after
                            else "btn-solid theme-danger btn-sm",
                        },
                        {
                            "label": "拒绝建议",
                            "action": "preference.reject",
                            "value": {"id": key},
                            "class": "btn-solid theme-secondary btn-sm",
                        },
                    ],
                }
            )
        blocks.append(self._form("", None))
        for key, value in self.store.items():
            blocks.extend(
                [
                    self._form(key, value),
                    {
                        "type": BlockType.BUTTONS,
                        "id": f"remove:{key}",
                        "buttons": [
                            {
                                "label": "删除偏好",
                                "action": "preference.remove",
                                "value": {"id": key},
                                "class": "btn-solid theme-danger btn-sm",
                            }
                        ],
                    },
                ]
            )
        return blocks
