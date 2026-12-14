import json

import pytest
from test_agent import CallbackRuntime, StubLLMPlugin

from config import load_config
from core.context import user_context
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.preference import PreferencePlugin
from plugins.preference.store import (
    Operation,
    Preference,
    PreferenceStore,
    Scope,
    Suggestion,
)


@pytest.fixture
def services(tmp_path):
    def start():
        sdk = CallbackRuntime()
        runtime = build_runtime(
            load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml"),
            llm=sdk,
            plugins=[StubLLMPlugin(), AgentPlugin(), PreferencePlugin()],
        )
        runtime.start()
        return runtime, runtime.services.require("agent"), sdk

    with user_context("preference-user"):
        yield start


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


def test_scope_changes_are_visible_in_live_agent_sessions(services):
    runtime, agent, sdk = services()
    try:
        service = runtime.services.require("preference")
        ask = agent.create_session("Ask", role="ask_instant")
        note = agent.create_session("Write", role="note_writer")
        service.create(text="Give the result first", scope="ask")
        (item,) = context(sdk, ask)
        assert context(sdk, note) == []
        service.delete(item["id"])
        assert context(sdk, ask) == []
        service.create(text="Explain why", scope="notes")
        assert context(sdk, note)[0]["text"] == "Explain why"
        assert sdk.sessions[note.id]["extensions"]["tools"] == []
    finally:
        runtime.stop()


def test_suggestions_require_acceptance_and_survive_restart(services):
    runtime, agent, sdk = services()
    try:
        ask = agent.create_session("Ask", role="ask_research")
        result = propose(sdk, ask, op="add", text="Explain conditions", scopes=["ask"])
        suggestion = result["details"]["id"]
        assert context(sdk, ask) == []
    finally:
        runtime.stop()
    runtime, agent, sdk = services()
    try:
        service = runtime.services.require("preference")
        assert service.list_all()["pending"][0]["id"] == suggestion
        service.resolve(suggestion, True)
        ask = agent.create_session("Ask", role="ask_research")
        assert context(sdk, ask)[0]["text"] == "Explain conditions"
        with pytest.raises(ValueError):
            service.resolve(suggestion, True)
    finally:
        runtime.stop()


@pytest.fixture
def store(tmp_path):
    database = PreferenceStore(tmp_path / "preferences.sqlite3")
    try:
        yield database
    finally:
        database.close()


def test_stale_suggestion_cannot_overwrite_manual_edit(store):
    original = Preference("Original", frozenset({Scope.ASK}))
    proposed = Preference("Proposed", original.scopes)
    manual = Preference("Manual edit", original.scopes)
    store.save(original)
    ((key, _),) = store.items()
    suggestion = store.propose(
        Operation.UPDATE, proposed, target=key, visible_scope=Scope.ASK
    )
    store.save(manual, key)
    with pytest.raises(ValueError):
        store.resolve(suggestion, accept=True)
    assert store.items() == [(key, manual)]
    assert store.suggestions() == [Suggestion(suggestion, original, proposed)]
    store.resolve(suggestion, accept=False)
    assert store.suggestions() == []
    assert store.items() == [(key, manual)]


def test_reopen_preserves_order_and_suggestion_snapshots(tmp_path):
    path = tmp_path / "preferences.sqlite3"
    first = Preference("Original", frozenset({Scope.ASK}))
    second = Preference("Notes", frozenset({Scope.NOTES}))
    replacement = Preference("'问答' ? \"笔记\"", frozenset({Scope.NOTES, Scope.ASK}))
    store = PreferenceStore(path)
    try:
        store.save(first)
        store.save(second)
        (a, _), (b, _) = store.items()
        change = store.propose(
            Operation.UPDATE, replacement, target=a, visible_scope=Scope.ASK
        )
        remove = store.propose(
            Operation.REMOVE, None, target=b, visible_scope=Scope.NOTES
        )
    finally:
        store.close()

    reopened = PreferenceStore(path)
    try:
        assert reopened.items() == [(a, first), (b, second)]
        assert reopened.suggestions() == [
            Suggestion(change, first, replacement),
            Suggestion(remove, second, None),
        ]
        reopened.resolve(change, accept=True)
        assert reopened.items() == [(a, replacement), (b, second)]
        reopened.resolve(remove, accept=True)
        assert reopened.items() == [(a, replacement)]
        assert reopened.suggestions() == []
    finally:
        reopened.close()


def test_hidden_or_deleted_target_cannot_be_changed(store):
    value = Preference("Notes", frozenset({Scope.NOTES}))
    store.save(value)
    ((key, _),) = store.items()
    with pytest.raises(ValueError):
        store.propose(Operation.REMOVE, None, target=key, visible_scope=Scope.ASK)
    pending = store.propose(
        Operation.REMOVE, None, target=key, visible_scope=Scope.NOTES
    )
    store.remove(key)
    with pytest.raises(ValueError):
        store.save(value, key)
    with pytest.raises(ValueError):
        store.remove(key)
    with pytest.raises(ValueError):
        store.resolve(pending, accept=True)
    assert store.items() == []
    assert store.suggestions() == [Suggestion(pending, value, None)]
