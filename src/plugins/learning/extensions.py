from __future__ import annotations

import json
from typing import Any

from core.agent_extensions import AgentExtension, AgentExtensionTool

from .embeddings import EmbeddingError
from .store import LearningError, Level

_PROMPTS = {
    "note_assistant": "分派的任务涉及内容详略时，必须用 learning_search 核实相关学情．没有记录表示尚未评估．",
    "ask_instant": "回答前必须用 learning_search 检索学情．学生明确展现掌握程度时，可用 record_learning 记录．不得将单纯提问、沉默或跳过记为不了解．",
    "ask_research": "回答前必须用 learning_search 检索学情．学生明确展现掌握程度时，可用 record_learning 记录．不得将单纯提问、沉默或跳过记为不了解．",
    "note_writer": "确定大纲前必须用 learning_search 检索前置概念与常用方法．proficient 的常规前置推导可从简．unfamiliar 或 impression 的薄弱环节宜补齐过渡．必须保留本课新授核心命题、必要前提与反例．没有记录表示尚未评估．",
    "note_review": "判断详略前必须用 learning_search 核对学情．已核实为 proficient 的常规前置推导可从简，不算遗漏．核心命题前提缺失或逻辑断裂仍按实际影响定级．",
}


def _error(error: Exception) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": str(error)}],
        "details": {},
        "isError": True,
    }


def register(plugin) -> None:
    agent = plugin.ctx.require("agent")
    registered = {role["id"] for role in agent.list_roles()}
    search = AgentExtensionTool(
        name="learning_search",
        label="查询学情",
        description="按语义和关键词检索学情．宜同时提供 query 和中英文核心术语 keywords．没有记录表示尚未评估．",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "keywords": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "default": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=lambda context: _search(plugin, context),
    )
    record = AgentExtensionTool(
        name="record_learning",
        label="记录学情",
        description="直接新增或更新学情．必须用完整句子转写学生表现作为 evidence，不得逐字引用．不得把单纯提问、沉默或跳过记为 unfamiliar．unfamiliar 表示明确不了解，impression 表示知道用途但细节不清，understand 表示能跟随推导，proficient 表示能独立运用．",
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "integer", "minimum": 1},
                "topic": {"type": "string", "minLength": 1},
                "level": {"type": "string", "enum": list(Level)},
                "evidence": {"type": "string", "minLength": 1},
                "source_message": {"type": "integer", "minimum": 1},
            },
            "required": ["topic", "level", "evidence"],
            "additionalProperties": False,
        },
        handler=lambda context: _record(plugin, context),
        needs_student_source=True,
    )
    for role, prompt in _PROMPTS.items():
        if role in registered:
            agent.register_extension(
                plugin.id,
                AgentExtension(
                    id=f"learning-{role}",
                    roles=(role,),
                    prompt=prompt,
                    tools=(search, record)
                    if role in ("ask_instant", "ask_research")
                    else (search,),
                ),
            )


def _search(plugin, context: dict[str, Any]) -> dict[str, Any]:
    values = context["parameters"]
    query = values.get("query")
    keywords = values.get("keywords", [])
    limit = values.get("limit", 5)
    if not isinstance(query, str) or not query.strip():
        return _error(LearningError("请填写搜索文本．"))
    if not isinstance(keywords, list) or not all(
        isinstance(item, str) for item in keywords
    ):
        return _error(LearningError("关键词必须是字符串数组．"))
    if type(limit) is not int or limit < 1:
        return _error(LearningError("搜索结果数量必须是正整数．"))
    try:
        rows = plugin.search_records(query, keywords=keywords, limit=limit)
    except (LearningError, EmbeddingError) as error:
        return _error(error)
    return {
        "content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False)}],
        "details": {},
    }


def _record(plugin, context: dict[str, Any]) -> dict[str, Any]:
    values = context["parameters"]
    source = context.get("student_source")
    messages = source() if source is not None else ()
    index = values.get("source_message", 1)
    if type(index) is not int or not 1 <= index <= len(messages):
        return _error(LearningError("请选择一条存在的学生消息作为依据．"))
    evidence = values.get("evidence")
    if isinstance(evidence, str) and evidence.strip() in messages[-index]:
        return _error(LearningError("请转写判断依据，不得直接引用学生消息．"))
    record_id = values.get("id")
    if record_id is not None and (
        type(record_id) is not int or not 1 <= record_id < 1 << 63
    ):
        return _error(LearningError("记录 ID 无效．"))
    try:
        saved = plugin._service.upsert(
            values.get("topic"), values.get("level"), evidence, record_id=record_id
        )
    except LearningError as error:
        return _error(error)
    return {
        "content": [],
        "details": {
            "record_id": saved["id"],
            "created": saved["created"],
        },
    }
