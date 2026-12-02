import json

import pytest

from config import load_config
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.preference import PreferencePlugin
from test_agent import CallbackRuntime, StubLLMPlugin


@pytest.fixture
def services(tmp_path):
    def start():
        sdk = CallbackRuntime()
        runtime = build_runtime(
            load_config(data_dir=tmp_path),
            llm=sdk,
            plugins=[StubLLMPlugin(), AgentPlugin(), PreferencePlugin()],
        )
        runtime.start()
        return runtime, runtime.services.require("agent"), sdk

    return start


def request(sdk, session, kind, name, arguments):
    return sdk.callback_handler(
        {
            "session_id": session.id,
            "role": session.role,
            "kind": kind,
            "name": name,
            "arguments": arguments,
        }
    )


def context(sdk, session):
    text = request(sdk, session, "context", "context", {})
    return json.loads(text.splitlines()[-1]) if text else []


def propose(sdk, session, **values):
    return request(
        sdk,
        session,
        "tool",
        "propose_preference",
        {"parameters": values, "workspace": {}},
    )


def test_scope_changes_in_live_session(services):
    runtime, agent, sdk = services()
    try:
        ask = agent.create_session("Ask", role="ask_instant")
        note = agent.create_session("Write", role="note_writer")
        assert runtime.ui.dispatch_action(
            "preference.save", {"text": "Give the result first", "ask": True}
        ).ok
        assert context(sdk, note) == []
        [item] = context(sdk, ask)
        hidden = propose(sdk, ask, op="remove", id="not-visible")
        assert hidden["isError"]
        assert runtime.ui.dispatch_action(
            "preference.save", {"id": item["id"], "text": "Explain why", "notes": True}
        ).ok
        assert context(sdk, ask) == []
        assert context(sdk, note) == [{"id": item["id"], "text": "Explain why"}]
        hidden = propose(sdk, ask, op="remove", id=item["id"])
        assert hidden["isError"]
        assert runtime.ui.dispatch_action("preference.remove", {"id": item["id"]}).ok
        assert context(sdk, note) == []
        assert sdk.sessions[note.id]["extensions"]["tools"] == []
        plain = agent.create_session("Unrelated")
        assert not sdk.sessions[plain.id]["extensions"].get("context")
    finally:
        runtime.stop()


def test_unlimited_suggestions_survive_restart(services):
    runtime, agent, sdk = services()
    long_text = "Attach the derivation, including the conditions on the domain. " * 3
    try:
        ask = agent.create_session("Ask", role="ask_research")
        for index in range(41):
            assert runtime.ui.dispatch_action(
                "preference.save", {"text": str(index), "notes": True}
            ).ok
        pending = [
            propose(sdk, ask, op="add", text=f"{index} {long_text}", scopes=["ask"])
            for index in range(9)
        ]
        ids = [result["details"]["id"] for result in pending]
        assert context(sdk, ask) == []
    finally:
        runtime.stop()
    runtime, agent, sdk = services()
    try:
        ask = agent.create_session("Ask", role="ask_research")
        note = agent.create_session("Write", role="note_writer")
        assert len(context(sdk, note)) == 41
        assert context(sdk, ask) == []
        assert runtime.ui.dispatch_action("preference.reject", {"id": ids[0]}).ok
        assert not runtime.ui.dispatch_action("preference.accept", {"id": ids[0]}).ok
        for key in ids[1:]:
            assert runtime.ui.dispatch_action("preference.accept", {"id": key}).ok
        assert not runtime.ui.dispatch_action("preference.accept", {"id": ids[-1]}).ok
        assert [item["text"] for item in context(sdk, ask)] == [
            f"{index} {long_text}" for index in range(1, 9)
        ]
    finally:
        runtime.stop()


def test_stale_suggestion_cannot_overwrite_edit(services):
    runtime, agent, sdk = services()
    try:
        ask = agent.create_session("Ask", role="ask_research")
        assert not runtime.ui.dispatch_action("preference.save", {"text": "None"}).ok
        assert runtime.ui.dispatch_action(
            "preference.save", {"text": "Original", "ask": True}
        ).ok
        [item] = context(sdk, ask)
        proposal = propose(
            sdk, ask, op="update", id=item["id"], text="Proposed", scopes=["ask"]
        )
        suggestion = {"id": proposal["details"]["id"]}
        assert runtime.ui.dispatch_action(
            "preference.save", {"id": item["id"], "text": "Manual edit", "ask": True}
        ).ok
        assert not runtime.ui.dispatch_action("preference.accept", suggestion).ok
        assert context(sdk, ask) == [{"id": item["id"], "text": "Manual edit"}]
        assert runtime.ui.dispatch_action("preference.reject", suggestion).ok
    finally:
        runtime.stop()
