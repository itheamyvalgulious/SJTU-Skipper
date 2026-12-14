from __future__ import annotations

import pytest

from core.agent_types import AgentEventType
from core.context import user_context
from plugins.agent.plugin import AgentService
from tests.test_agent import _make_agent_runtime


def _persistent_files(tmp_path):
    return {f for f in tmp_path.rglob("*") if not f.name.endswith(("-wal", "-shm"))}


@user_context("writer")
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
    files_before = _persistent_files(tmp_path)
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
        assert _persistent_files(tmp_path) == files_before
    finally:
        runtime.stop()


@user_context("writer")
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
    files_before = _persistent_files(tmp_path)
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
        assert _persistent_files(tmp_path) == files_before
    finally:
        runtime.stop()


def test_log_scope_and_owner_isolation(tmp_path):
    runtime, agent, sdk, _ = _make_agent_runtime(tmp_path)
    updates = []
    runtime.bus.on("agent.log.updated", updates.append)
    meta = {"phase": "note", "step_id": "write"}
    try:
        with user_context("alice"):
            first = agent.create_session("first", class_id="same", meta=meta)
            second = agent.create_session(
                "second", class_id="same", scope_kind="course", meta=meta
            )
            assert agent.list_logs() == [
                {
                    "session_id": second.id,
                    "scope_kind": "course",
                    "class_id": "same",
                    **meta,
                },
                {
                    "session_id": first.id,
                    "scope_kind": "class",
                    "class_id": "same",
                    **meta,
                },
            ]
            assert agent.run(first.id, "Write notes").error is None
        with user_context("bob"):
            own = agent.create_session("own", class_id="same", meta=meta)
            assert [entry["session_id"] for entry in agent.list_logs()] == [own.id]
            assert [entry["id"] for entry in agent.list_sessions()] == [own.id]
            assert agent.get_session(first.id) is None
            assert agent.session_workspace(first.id) is None
            with pytest.raises(KeyError):
                agent.get_log(first.id)
            with pytest.raises(KeyError):
                agent.send_message(first.id, first.id, "Change it")
            with pytest.raises(KeyError):
                agent.run(first.id, "Continue")
            with pytest.raises(KeyError):
                agent.cancel(first.id)
            before = len(sdk.calls)
            assert not agent.message(first.id, "Change it")["accepted"]
            assert not agent.message(first.id + "-review", "Change it")["accepted"]
            assert not agent.compact(first.id)["ok"]
            agent.close(first.id)
            assert len(sdk.calls) == before
        with user_context("alice"):
            assert agent.get_log(first.id)["state"] == "completed"
            agent.close(first.id)
        assert runtime.bus.flush()
        events = [event for event in updates if event.get("session_id") == first.id]
        assert [
            event.get("user_id") for event in events if event.get("sessions_changed")
        ] == ["alice", "alice"]
        assert {
            event.get("user_id")
            for event in events
            if not event.get("sessions_changed")
        } == {"alice"}
    finally:
        runtime.stop()
    assert not sdk.sessions
