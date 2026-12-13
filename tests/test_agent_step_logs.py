from __future__ import annotations

import pytest

from core.agent_types import AgentEventType
from plugins.agent.plugin import AgentService
from tests.test_agent import _make_agent_runtime


def test_agent_step_log_exists_only_until_close(tmp_path):
    final_block = {
        "id": "text-1",
        "kind": "text",
        "status": "completed",
        "text": "Final answer",
    }

    def script(sdk, params):
        yield {"type": "event", "name": "agent.run.ready", "data": {}}
        yield {
            "type": "event",
            "name": "agent.execution",
            "data": {
                "block": {
                    "id": "text-1",
                    "kind": "text",
                    "status": "streaming",
                    "text": "Draft",
                }
            },
        }
        yield {
            "type": "event",
            "name": "agent.execution",
            "data": {"block": final_block},
        }
        yield {"type": "result", "result": {"final_message": "Final answer"}}

    runtime, agent, _sdk, _settings = _make_agent_runtime(tmp_path, script)
    files_before = set(tmp_path.rglob("*"))
    try:
        session = agent.create_session(
            "writer", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        admission = []

        def on_event(event):
            if event.type == AgentEventType.RUN_READY:
                admission.append(
                    agent.get_log(session.id)["agents"][session.id]["can_message"]
                )

        assert agent.run(session.id, "Write notes", on_event=on_event).error is None
        log = agent.get_log(session.id)
        assert admission == [True]
        assert log["state"] == "completed"
        assert log["agents"][session.id]["can_message"] is False
        assert log["agents"][session.id]["blocks"] == [final_block]
        restarted = AgentService(agent._ctx)
        with pytest.raises(KeyError):
            restarted.get_log(session.id)
        agent.close(session.id)
        with pytest.raises(KeyError):
            agent.get_log(session.id)
        with pytest.raises(KeyError):
            agent.send_message(session.id, session.id, "Change it")
        assert set(tmp_path.rglob("*")) == files_before
    finally:
        runtime.stop()


def test_same_step_sessions_are_independent(tmp_path):
    def script(sdk, params):
        yield {
            "type": "event",
            "name": "agent.execution",
            "data": {
                "block": {
                    "id": "text",
                    "kind": "text",
                    "status": "completed",
                    "text": params["instruction"],
                }
            },
        }
        yield {"type": "result", "result": {"final_message": params["instruction"]}}

    runtime, agent, _, _ = _make_agent_runtime(tmp_path, script)
    files_before = set(tmp_path.rglob("*"))
    instructions = ["Original", "Revised"]
    try:
        first = agent.create_session(
            "first", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        agent.run(first.id, instructions[0])
        second = agent.create_session(
            "second", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        assert [item["session_id"] for item in agent.list_logs()] == [
            second.id,
            first.id,
        ]
        assert agent.get_log(second.id)["agents"] == {}
        agent.run(second.id, instructions[1])
        log = agent.get_log(second.id)
        assert log["agents"][second.id]["blocks"][0]["text"] == instructions[1]
        original = agent.get_log(first.id)["agents"][first.id]
        assert original["blocks"][0]["text"] == instructions[0]
        agent.close(first.id)
        with pytest.raises(KeyError):
            agent.get_log(first.id)
        assert agent.get_log(second.id) == log
        runtime.stop()
        assert agent.list_logs() == []
        restarted = AgentService(agent._ctx)
        with pytest.raises(KeyError):
            restarted.get_log(second.id)
        assert set(tmp_path.rglob("*")) == files_before
    finally:
        runtime.stop()
