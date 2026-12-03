from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .agent_types import (
    AgentEventType,
    ExecutionBlockKind,
    ExecutionBlockStatus,
    ExecutionRole,
    ExecutionStatus,
)


def execution_agent(
    key: str, role: ExecutionRole, label: str, model: str = "", *, session_id: str = ""
) -> dict[str, Any]:
    return {
        "id": key,
        "session_id": session_id,
        "role": role,
        "label": label,
        "status": ExecutionStatus.RUNNING,
        "review_passed": False,
        "model": model,
        "thinking": "",
        "context_tokens": 0,
        "context_window": 0,
        "llm_seconds": 0,
        "tool_seconds": 0,
        "output_tokens": 0,
        "tokens_per_second": 0,
        "blocks": [],
    }


def merge_execution_block(agent: dict[str, Any], block: Mapping[str, Any]) -> None:
    blocks = agent["blocks"]
    row = {
        **block,
        "kind": ExecutionBlockKind(block["kind"]),
        "status": ExecutionBlockStatus(block["status"]),
    }
    for index, existing in enumerate(blocks):
        if existing["id"] == row["id"]:
            blocks[index] = row
            return
    blocks.append(row)


def apply_execution_event(
    agents: dict[str, Any],
    name: str,
    data: Mapping[str, Any],
    *,
    reviewer_label: str,
) -> None:
    if name == AgentEventType.FILE:
        for agent in agents.values():
            agent["review_passed"] = False
        return
    if name == AgentEventType.REVIEWER:
        key = data["reviewer_id"]
        agent = agents.get(key)
        if agent is None:
            agent = agents[key] = execution_agent(
                key, ExecutionRole.REVIEWER, reviewer_label, session_id=key
            )
        finished = data.get("finished")
        if finished is False:
            agent.update(status=ExecutionStatus.RUNNING, review_passed=False)
            return
        if finished is True:
            agent.update(status=ExecutionStatus.COMPLETED, review_passed=False)
            try:
                report = json.loads(data["content"])
                passed = report["correct"]
            except (KeyError, ValueError, TypeError):
                return
            if not isinstance(passed, bool):
                return
            agent["review_passed"] = passed and not data.get("stale")
            block = {
                "id": f"{key}:review:{data.get('round')}",
                "kind": ExecutionBlockKind.REVIEW,
                "status": ExecutionBlockStatus.COMPLETED,
                "round": data.get("round"),
                "text": data.get("content"),
                "report": report,
            }
            source_ids = set(data.get("block_ids") or ())
            if source_ids:
                agent["blocks"] = [
                    row for row in agent["blocks"] if row["id"] not in source_ids
                ]
            merge_execution_block(agent, block)
            return
        name = data.get("event") or ""
    else:
        agent = agents["main"]
    if name == AgentEventType.EXECUTION:
        agent.update(data.get("metrics") or {})
        if block := data.get("block"):
            merge_execution_block(agent, block)
