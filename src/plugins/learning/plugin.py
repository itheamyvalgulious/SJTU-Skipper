"""Manage student assessments and search confirmed records."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

import numpy as np

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.plugin import Plugin, PluginContext
from core.ui import ActionResult, BlockType, FormInputType

from .embeddings import EmbeddingClient, EmbeddingError, EmbeddingSettings
from .store import (
    LEVEL_LABELS,
    Assessment,
    LearningError,
    LearningStore,
    Level,
    VectorSpace,
)

PROPOSE_ROLES = ("ask_instant", "ask_research", "teaching")
SEARCH_ROLES = (*PROPOSE_ROLES, "teaching_plan")
RECORDS_BLOCK = "learning.records"


def _values(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    nested = payload.get("values")
    return nested if isinstance(nested, Mapping) else payload


def _assessment(values: Mapping[str, Any]) -> Assessment:
    topic = values.get("topic")
    if not isinstance(topic, str) or not topic.strip():
        raise LearningError("请填写知识点或方法．")
    evidence = values.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        raise LearningError("请填写判断依据．")
    try:
        level = Level(values.get("level"))
    except ValueError:
        raise LearningError("请选择有效的掌握程度．") from None
    return Assessment(topic, level, evidence)


def _record_id(value: Any) -> int:
    if type(value) is not int or not 1 <= value < 1 << 63:
        raise LearningError("记录 ID 无效．请刷新列表后重试．")
    return value


def _form_id(values: Mapping[str, Any]) -> int:
    raw = values.get("id")
    if isinstance(raw, str):
        try:
            raw = int(raw)
        except ValueError:
            pass
    return _record_id(raw)


def _text(text: str, **fields: Any) -> dict[str, Any]:
    return {"type": BlockType.TEXT, "text": text, **fields}


def _assessment_text(assessment: Assessment) -> str:
    return (
        f"知识点或方法：{assessment.topic}\n"
        f"掌握程度：{LEVEL_LABELS[assessment.level]}\n"
        f"判断依据：{assessment.evidence}"
    )


def _tool_error(error: LearningError | EmbeddingError) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": str(error)}],
        "details": {},
        "isError": True,
    }


class LearningPlugin(Plugin):
    id = "learning"
    requires = ("settings", "agent")
    optional_requires = ("ask", "teaching")
    action_namespace = "learning"

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.store = LearningStore(ctx.data_dir / self.id / "assessments.sqlite3")
        self._embedding_settings = EmbeddingSettings(ctx)
        self._encoder = EmbeddingClient()
        for action, handler in (
            ("learning.save", self._save_record),
            (
                "learning.remove",
                partial(self._apply_id, self.store.remove, "已删除学情记录．"),
            ),
            (
                "learning.accept",
                partial(self._apply_id, self.store.accept, "已接受学情建议．"),
            ),
            (
                "learning.reject",
                partial(self._apply_id, self.store.reject, "已拒绝学情建议．"),
            ),
            ("learning.search", self._search_action),
            ("learning.rebuild_index", self._rebuild_index),
        ):
            ctx.ui.register_action(action, handler, plugin_id=self.id)
        self.settings.register_section(self.id, "学情", self._render_settings)
        self._register_tools()

    def teardown(self) -> None:
        self.settings.unregister_section(self.id)
        self._encoder.close()
        self.store.close()

    def _register_tools(self) -> None:
        agent = self.ctx.require("agent")
        registered = {role["id"] for role in agent.list_roles()}
        search_roles = tuple(role for role in SEARCH_ROLES if role in registered)
        if search_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="learning-search",
                    roles=search_roles,
                    tools=(
                        AgentExtensionTool(
                            name="learning_search",
                            label="查询学情",
                            description=(
                                "用英文搜索已确认的学情记录．返回 ID、知识点或方法、掌握程度、依据和分数．"
                                "排名只供核对，不能据此认定是同一知识点．"
                                "未找到记录表示未评估，不表示不了解．"
                            ),
                            parameters={
                                "type": "object",
                                "properties": {
                                    "query": {"type": "string", "minLength": 1},
                                    "limit": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "default": 5,
                                    },
                                },
                                "required": ["query"],
                                "additionalProperties": False,
                            },
                            handler=self._search_tool,
                        ),
                    ),
                ),
            )
        propose_roles = tuple(role for role in PROPOSE_ROLES if role in registered)
        if propose_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="learning-suggest",
                    roles=propose_roles,
                    tools=(
                        AgentExtensionTool(
                            name="propose_learning",
                            label="提出学情建议",
                            description=(
                                "提出一条学情建议．学生在设置中接受后，建议才生效．"
                                "更新记录时传入 learning_search 返回的记录 ID．"
                                "知识点或方法必须使用通用英文名称，例如 binary search．"
                                "必须用完整句子转写学生的陈述或解题表现，保留原意，不得逐字引用．"
                                "不得把提问、沉默或请求换一种解法当作判断依据．\n"
                                "- unfamiliar：学生明确表示不了解该知识点．\n"
                                "- impression：学生能说出用途，细节不清楚．\n"
                                "- understand：学生看得懂给出的推导．\n"
                                "- proficient：学生能独立运用．"
                            ),
                            parameters={
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer", "minimum": 1},
                                    "topic": {"type": "string", "minLength": 1},
                                    "level": {
                                        "type": "string",
                                        "enum": [level.value for level in Level],
                                    },
                                    "evidence": {"type": "string", "minLength": 1},
                                    "source_message": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "description": "从最近一条学生消息倒数，1 为最近一条．",
                                    },
                                },
                                "required": ["topic", "level", "evidence"],
                                "additionalProperties": False,
                            },
                            handler=self._propose_tool,
                            needs_student_source=True,
                        ),
                    ),
                ),
            )

    def _propose_tool(self, context: dict[str, Any]) -> dict[str, Any]:
        values = context["parameters"]
        try:
            assessment = _assessment(values)
            student_source = context.get("student_source")
            messages = student_source() if student_source is not None else ()
            source_message = values.get("source_message", 1)
            if type(source_message) is not int or not 1 <= source_message <= len(
                messages
            ):
                raise LearningError("请选择一条存在的学生消息作为依据．")
            if assessment.evidence.strip() in messages[-source_message]:
                raise LearningError("请转写判断依据，不要直接引用学生消息．")
            record_id = _record_id(values["id"]) if "id" in values else None
            suggestion_id = self.store.propose(assessment, record_id=record_id)
        except LearningError as error:
            return _tool_error(error)
        self.ctx.ui.refresh(self.id)
        return {
            "content": [{"type": "text", "text": "已提交学情建议，待学生确认．"}],
            "details": {"suggestion_id": suggestion_id, "status": "pending"},
        }

    def _search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        generation = self.store.begin_search()
        if generation is None:
            return []
        config = self._embedding_settings.snapshot()
        query_batch = self._encoder.embed(config, [query])
        query_vector = query_batch.vectors[0]
        space = VectorSpace(
            config.base_url, config.model, query_batch.model, len(query_vector)
        )
        indexed = self.store.indexed_records(space, generation)
        missing = [record for record, blob in indexed if blob is None]
        if missing:
            batch = self._encoder.embed(
                config, [record.assessment.topic for record in missing]
            )
            if (
                batch.model != space.response_model
                or batch.vectors.shape[1] != space.dimensions
            ):
                raise EmbeddingError(
                    "搜索失败：向量端点返回的模型或维数不一致．请检查向量模型设置．"
                )
            self.store.save_vectors(
                space,
                generation,
                (
                    (
                        record.id,
                        record.assessment.topic,
                        vector.astype("<f4", copy=False).tobytes(),
                    )
                    for record, vector in zip(missing, batch.vectors, strict=True)
                ),
            )
            indexed = self.store.indexed_records(space, generation)
        matched = [(record, blob) for record, blob in indexed if blob is not None]
        if not matched:
            return []
        matrix = np.empty((len(matched), space.dimensions), dtype=np.float32)
        for index, (_, blob) in enumerate(matched):
            matrix[index] = np.frombuffer(blob, dtype="<f4")
        scores = matrix @ query_vector
        # The store orders records by ID. A stable sort preserves this order for ties.
        order = np.argsort(-scores, kind="stable")[:limit]
        return [
            {
                "id": matched[index][0].id,
                "topic": matched[index][0].assessment.topic,
                "level": matched[index][0].assessment.level.value,
                "evidence": matched[index][0].assessment.evidence,
                "score": float(scores[index]),
            }
            for index in order
        ]

    def _search_tool(self, context: dict[str, Any]) -> dict[str, Any]:
        values = context["parameters"]
        query, limit = values.get("query"), values.get("limit", 5)
        if not isinstance(query, str) or not query.strip():
            return _tool_error(LearningError("请填写搜索文本．"))
        if type(limit) is not int or limit < 1:
            return _tool_error(LearningError("搜索结果数量必须是正整数．"))
        try:
            rows = self._search(query, limit)
        except (LearningError, EmbeddingError) as error:
            return _tool_error(error)
        return {
            "content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False)}],
            "details": {},
        }

    def _search_action(self, payload: dict[str, Any]) -> ActionResult:
        query = _values(payload).get("query", "")
        if not isinstance(query, str):
            return ActionResult(ok=False, message="请填写搜索文本．", refresh=False)
        if not query.strip():
            return ActionResult(data={"blocks": None}, refresh=False)
        try:
            rows = self._search(query)
        except (LearningError, EmbeddingError) as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        blocks = [
            _text(
                f"记录 #{row['id']}\n"
                f"{_assessment_text(Assessment(row['topic'], Level(row['level']), row['evidence']))}\n"
                f"相似度：{row['score']:.3f}",
                id=f"learning.match.{row['id']}",
            )
            for row in rows
        ]
        return ActionResult(
            data={"blocks": blocks or [_text("未找到已确认的学情记录．")]},
            refresh=False,
        )

    def _rebuild_index(self, _payload: dict[str, Any]) -> ActionResult:
        self.store.clear_vectors()
        return ActionResult(message="已清除旧索引．下次搜索时重建．", refresh=False)

    def _save_record(self, payload: dict[str, Any]) -> ActionResult:
        values = _values(payload)
        try:
            assessment = _assessment(values)
            if "id" in values:
                self.store.update(_form_id(values), assessment)
            else:
                self.store.create(assessment)
        except LearningError as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        return ActionResult(message="已保存学情记录．")

    @staticmethod
    def _apply_id(
        apply: Callable[[int], None], message: str, payload: dict[str, Any]
    ) -> ActionResult:
        try:
            apply(_form_id(_values(payload)))
        except LearningError as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        return ActionResult(message=message)

    @staticmethod
    def _record_form(
        assessment: Assessment | None = None, record_id: int | None = None
    ) -> dict[str, Any]:
        level_options = [{"value": "", "label": "选择掌握程度"}]
        level_options.extend(
            {"value": level.value, "label": label}
            for level, label in LEVEL_LABELS.items()
        )
        fields: list[dict[str, Any]] = [
            {
                "name": "topic",
                "label": "知识点或方法（英文）",
                "input": FormInputType.TEXTAREA,
                "value": assessment.topic if assessment else "",
                "rows": 2,
            },
            {
                "name": "level",
                "label": "掌握程度",
                "input": FormInputType.SELECT,
                "value": assessment.level.value if assessment else "",
                "options": level_options,
            },
            {
                "name": "evidence",
                "label": "判断依据",
                "placeholder": "用完整句子概述依据",
                "input": FormInputType.TEXTAREA,
                "value": assessment.evidence if assessment else "",
                "rows": 2,
            },
        ]
        if record_id is not None:
            fields.append({"name": "id", "value": record_id, "hidden": True})
        return {
            "type": BlockType.FORM,
            "id": f"learning.record.{record_id}"
            if record_id is not None
            else "learning.create",
            "title": "编辑记录" if record_id is not None else "新建记录",
            "fields": fields,
            "submit": {
                "label": "保存记录",
                "action": "learning.save",
                "class": "btn-solid theme-primary btn-sm"
                if record_id is not None
                else "btn-solid theme-primary",
            },
        }

    def _render_settings(self) -> list[dict[str, Any]]:
        records = self.store.records()
        record_list = (
            {
                "type": BlockType.CARDS,
                "id": RECORDS_BLOCK,
                "items": [
                    {
                        "id": record.id,
                        "title": f"记录 #{record.id}",
                        "blocks": [self._record_form(record.assessment, record.id)],
                        "actions": [
                            {
                                "label": "删除记录",
                                "action": "learning.remove",
                                "value": {"id": record.id},
                                "class": "btn-solid theme-danger btn-sm",
                            }
                        ],
                    }
                    for record in records
                ],
            }
            if records
            else _text(
                "还没有已确认的学情记录．可以新建记录或接受学情建议．", id=RECORDS_BLOCK
            )
        )
        blocks = [
            self._embedding_settings.render(),
            {
                "type": BlockType.BUTTONS,
                "id": "learning.index",
                "buttons": [{"label": "重建索引", "action": "learning.rebuild_index"}],
            },
            self._record_form(),
            {
                "type": BlockType.FORM,
                "id": "learning.search",
                "title": "搜索学情",
                "fields": [
                    {
                        "name": "query",
                        "label": "英文搜索文本",
                        "input": FormInputType.TEXT,
                    }
                ],
                "submit": {
                    "label": "搜索",
                    "action": "learning.search",
                    "class": "btn-outline theme-secondary",
                },
                "result": {"fallback_id": RECORDS_BLOCK},
            },
            record_list,
        ]
        suggestions = self.store.suggestions()
        if suggestions:
            blocks.append(
                {
                    "type": BlockType.CARDS,
                    "id": "learning.suggestions",
                    "items": [
                        {
                            "id": suggestion.id,
                            "title": (
                                f"建议更新记录 #{suggestion.record_id}"
                                if suggestion.prior is not None
                                else "建议新建记录"
                            ),
                            "blocks": [
                                *(
                                    [
                                        _text(
                                            f"原记录\n{_assessment_text(suggestion.prior)}"
                                        )
                                    ]
                                    if suggestion.prior is not None
                                    else []
                                ),
                                _text(
                                    f"拟保存的记录\n{_assessment_text(suggestion.proposed)}"
                                ),
                            ],
                            "actions": [
                                {
                                    "label": "接受建议",
                                    "action": "learning.accept",
                                    "value": {"id": suggestion.id},
                                    "class": "btn-solid theme-primary btn-sm",
                                },
                                {
                                    "label": "拒绝建议",
                                    "action": "learning.reject",
                                    "value": {"id": suggestion.id},
                                },
                            ],
                        }
                        for suggestion in suggestions
                    ],
                }
            )
        return blocks
