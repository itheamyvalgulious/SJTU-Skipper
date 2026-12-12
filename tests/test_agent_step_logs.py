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
    files_before = {f for f in tmp_path.rglob("*") if not f.name.endswith(("-wal", "-shm"))}
    try:
        session = agent.create_session(
            "writer", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        admission = []

        def on_event(event):
            if event.type == AgentEventType.RUN_READY:
                admission.append(agent.get_log("class", "note", "write")["can_message"])

        assert agent.run(session.id, "Write notes", on_event=on_event).error is None
        log = agent.get_log("class", "note", "write")
        assert admission == [True]
        assert log["state"] == "completed"
        assert log["can_message"] is False
        assert log["agents"][session.id]["blocks"] == [final_block]
        restarted = AgentService(agent._ctx)
        with pytest.raises(KeyError):
            restarted.get_log("class", "note", "write")
        agent.close(session.id)
        with pytest.raises(KeyError):
            agent.get_log("class", "note", "write")
        with pytest.raises(KeyError):
            agent.send_message("class", "note", "write", "Change it")
        assert {f for f in tmp_path.rglob("*") if not f.name.endswith(("-wal", "-shm"))} == files_before
    finally:
        runtime.stop()


def test_new_session_replaces_previous_step_log(tmp_path):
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
    files_before = {f for f in tmp_path.rglob("*") if not f.name.endswith(("-wal", "-shm"))}
    instructions = ["Original", "Revised"]
    try:
        first = agent.create_session(
            "first", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        agent.run(first.id, instructions[0])
        second = agent.create_session(
            "second", class_id="class", meta={"phase": "note", "step_id": "write"}
        )
        log = agent.get_log("class", "note", "write")
        assert log["agent_session_id"] == second.id
        assert log["agents"] == {}
        agent.run(first.id, instructions[0])
        assert agent.get_log("class", "note", "write") == log
        agent.close(first.id)
        assert agent.get_log("class", "note", "write") == log
        agent.run(second.id, instructions[1])
        log = agent.get_log("class", "note", "write")
        assert set(log["agents"]) == {second.id}
        assert log["agents"][second.id]["blocks"][0]["text"] == instructions[1]
        runtime.stop()
        with pytest.raises(KeyError):
            agent.get_log("class", "note", "write")
        restarted = AgentService(agent._ctx)
        with pytest.raises(KeyError):
            restarted.get_log("class", "note", "write")
        assert {f for f in tmp_path.rglob("*") if not f.name.endswith(("-wal", "-shm"))} == files_before
    finally:
        runtime.stop()
