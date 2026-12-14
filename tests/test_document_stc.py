import json

import pytest
from test_agent import CallbackRuntime, StubLLMPlugin

from config import load_config
from core.context import user_context
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.document_stc import DocumentSTCPlugin
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin


@pytest.fixture
def stc_runtime(tmp_path):
    sdk = CallbackRuntime()
    runtime = build_runtime(
        load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml"),
        llm=sdk,
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
            DocumentSTCPlugin(),
        ],
    )
    runtime.start()
    try:
        with user_context("writer"):
            yield runtime, runtime.services.require("agent"), sdk
    finally:
        runtime.stop()


def review_session(agent, tmp_path):
    note = tmp_path / "note.md"
    note.write_text("显著。\n", encoding="utf-8")
    source = tmp_path / "source.md"
    source.write_text("来源．\n", encoding="utf-8")
    session = agent.create_session(
        "writer",
        role="note_writer",
        files={"note_knowledge.md": note, "source.md": source},
        meta={
            "review": {
                "role": "note_review",
                "targets": ["note_knowledge.md"],
                "sources": ["source.md"],
            }
        },
    )
    return session, {"note_knowledge.md": str(note), "source.md": str(source)}


def callback(sdk, session, workspace, kind, name, **arguments):
    return sdk.callback_handler(
        {
            "session_id": session.id + "-review",
            "role": sdk.sessions[session.id]["meta"]["review"]["role"],
            "kind": kind,
            "name": name,
            "arguments": {"workspace": workspace, **arguments},
        }
    )


def test_check_gate_targets_note(stc_runtime, tmp_path):
    _, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    hook = lambda calls: callback(
        sdk,
        session,
        workspace,
        "completion_hook",
        "document_stc/check",
        text="{}",
        tool_calls=calls,
    )
    tool = lambda path: callback(
        sdk, session, workspace, "tool", "check_stc", parameters={"path": path}
    )
    assert hook([])["continue"]
    denied = tool("../note.md")
    assert denied["isError"]
    assert hook([{"name": "check_stc", "result": denied}])["continue"]
    source = tool("source.md")
    assert hook([{"name": "check_stc", "result": source}])["continue"]
    result = tool("note_knowledge.md")
    assert not result["isError"]
    assert result["details"] == {
        "file": json.loads(result["content"][0]["text"])["file"]
    }
    assert {
        issue["rule"] for issue in json.loads(result["content"][0]["text"])["issues"]
    } == {"G5", "G17"}
    assert hook([{"name": "check_stc", "result": result}]) is None
    assert (tmp_path / "note.md").read_text(encoding="utf-8") == "显著。\n"


@pytest.mark.parametrize("role", ["note_writer", "ask_instant", "ask_research"])
def test_disable_preserves_live_callback(stc_runtime, tmp_path, role):
    runtime, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    settings = runtime.services.require("settings")
    settings.set("document_stc.enabled", False)
    assert runtime.bus.flush()
    fresh = agent.create_session("disabled", role=role)
    assert sdk.sessions[fresh.id]["extensions"]["prompts"] == []
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        "check_stc",
        parameters={"path": "note_knowledge.md"},
    )
    assert json.loads(result["content"][0]["text"])["errors"] > 0
    settings.set("document_stc.enabled", True)
    assert runtime.bus.flush()
    restored = agent.create_session("restored", role="note_review")
    assert "check_stc" in {
        tool["name"] for tool in sdk.sessions[restored.id]["extensions"]["tools"]
    }
    runtime.plugins.unload("document_stc")
    plain = agent.create_session("unloaded", role="note_review")
    assert "check_stc" not in {
        tool["name"] for tool in sdk.sessions[plain.id]["extensions"]["tools"]
    }


@pytest.mark.parametrize("role", ["note_chunk", "ask_instant", "ask_research"])
def test_tool_is_review_only(stc_runtime, tmp_path, role):
    _, agent, sdk = stc_runtime
    session, _ = review_session(agent, tmp_path)
    writer = sdk.sessions[session.id]["extensions"]
    assert "check_stc" not in {tool["name"] for tool in writer["tools"]}
    assert "check_stc" in {tool["name"] for tool in writer["reviewer"]["tools"]}
    chunk = agent.create_session("chunk", role=role)
    assert sdk.sessions[chunk.id]["extensions"]["tools"] == []
    plain = agent.create_session("plain")
    assert sdk.sessions[plain.id]["extensions"]["prompts"] == []


def test_custom_dictionary_updates_live_tool(stc_runtime, tmp_path):
    runtime, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    settings = runtime.services.require("settings")
    (tmp_path / "note.md").write_text("自定义词 显著。\n", encoding="utf-8")
    entries = [
        {
            "avoid": "自定义词",
            "type": "行话",
            "why": "含义不明确",
            "use": "写明具体对象",
        }
    ]
    settings.set("document_stc.avoid", json.dumps(entries, ensure_ascii=False))
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        "check_stc",
        parameters={"path": "note_knowledge.md"},
    )
    assert not result["isError"]
    issues = json.loads(result["content"][0]["text"])["issues"]
    assert {issue["match"] for issue in issues} == {"自定义词", "。"}
    custom = next(issue for issue in issues if issue["match"] == "自定义词")
    assert custom["reason"] == "含义不明确"
    assert custom["suggestion"] == "写明具体对象"
    saved = load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml")
    assert saved.server_settings["document_stc.avoid"] == entries
    settings.set("document_stc.avoid", [])
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        "check_stc",
        parameters={"path": "note_knowledge.md"},
    )
    assert {
        issue["rule"] for issue in json.loads(result["content"][0]["text"])["issues"]
    } == {"G17"}


@pytest.mark.parametrize("entries", [{}, [{"avoid": "自定义词"}], [None]])
def test_invalid_dictionary_reports_tool_error(stc_runtime, tmp_path, entries):
    runtime, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    runtime.services.require("settings").set("document_stc.avoid", entries)
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        "check_stc",
        parameters={"path": "note_knowledge.md"},
    )
    assert result["isError"]
