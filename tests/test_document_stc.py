import json

import pytest

from config import load_config
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.conversation import ConversationPlugin
from plugins.document_stc import DocumentSTCPlugin
from plugins.document_stc.plugin import AVOID_KEY, ENABLED_KEY, TOOL_NAME
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from plugins.teaching import TeachingPlugin
from test_agent import CallbackRuntime, StubLLMPlugin


@pytest.fixture
def stc_runtime(tmp_path):
    sdk = CallbackRuntime()
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=sdk,
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
            ConversationPlugin(),
            TeachingPlugin(),
            DocumentSTCPlugin(),
        ],
    )
    runtime.start()
    try:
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


def test_check_gate_requires_success_on_note(stc_runtime, tmp_path):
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
        sdk, session, workspace, "tool", TOOL_NAME, parameters={"path": path}
    )
    assert hook([])["continue"]
    denied = tool("../note.md")
    assert denied["isError"]
    assert hook([{"name": TOOL_NAME, "result": denied}])["continue"]
    source = tool("source.md")
    assert hook([{"name": TOOL_NAME, "result": source}])["continue"]
    result = tool("note_knowledge.md")
    assert not result["isError"]
    assert json.loads(result["content"][0]["text"]) == result["details"]
    assert {issue["rule"] for issue in result["details"]["issues"]} == {"G5", "G17"}
    assert hook([{"name": TOOL_NAME, "result": result}]) is None
    assert (tmp_path / "note.md").read_text(encoding="utf-8") == "显著。\n"


def test_disable_preserves_live_callback(stc_runtime, tmp_path):
    runtime, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    settings = runtime.services.require("settings")
    settings.set(ENABLED_KEY, False)
    assert runtime.bus.flush()
    fresh = agent.create_session("disabled", role="note_writer")
    assert sdk.sessions[fresh.id]["extensions"]["prompts"] == []
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        TOOL_NAME,
        parameters={"path": "note_knowledge.md"},
    )
    assert result["details"]["errors"] > 0
    settings.set(ENABLED_KEY, True)
    assert runtime.bus.flush()
    restored = agent.create_session("restored", role="note_review")
    assert [
        tool["name"] for tool in sdk.sessions[restored.id]["extensions"]["tools"]
    ] == [TOOL_NAME]
    runtime.plugins.unload("document_stc")
    plain = agent.create_session("unloaded", role="note_review")
    assert sdk.sessions[plain.id]["extensions"]["tools"] == []


def test_tool_is_review_only(stc_runtime, tmp_path):
    _, agent, sdk = stc_runtime
    session, _ = review_session(agent, tmp_path)
    writer = sdk.sessions[session.id]["extensions"]
    assert writer["tools"] == []
    assert [tool["name"] for tool in writer["reviewer"]["tools"]] == [TOOL_NAME]
    chunk = agent.create_session("chunk", role="note_chunk")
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
    settings.set(AVOID_KEY, json.dumps(entries, ensure_ascii=False))
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        TOOL_NAME,
        parameters={"path": "note_knowledge.md"},
    )
    assert not result["isError"]
    issues = result["details"]["issues"]
    assert {issue["match"] for issue in issues} == {"自定义词", "。"}
    custom = next(issue for issue in issues if issue["match"] == "自定义词")
    assert custom["reason"] == "含义不明确"
    assert custom["suggestion"] == "写明具体对象"
    from plugins.settings.store import SettingsStore

    assert SettingsStore(tmp_path / "settings.json").get(AVOID_KEY) == entries
    settings.set(AVOID_KEY, [])
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        TOOL_NAME,
        parameters={"path": "note_knowledge.md"},
    )
    assert {issue["rule"] for issue in result["details"]["issues"]} == {"G17"}


@pytest.mark.parametrize("entries", [{}, [{"avoid": "自定义词"}], [None]])
def test_invalid_dictionary_reports_tool_error(stc_runtime, tmp_path, entries):
    runtime, agent, sdk = stc_runtime
    session, workspace = review_session(agent, tmp_path)
    runtime.services.require("settings").set(AVOID_KEY, entries)
    result = callback(
        sdk,
        session,
        workspace,
        "tool",
        TOOL_NAME,
        parameters={"path": "note_knowledge.md"},
    )
    assert result["isError"]
    assert "avoid、type、why 和 use" in result["details"]["error"]


def test_teaching_review_checks_targets_not_sources(stc_runtime, tmp_path):
    _, agent, sdk = stc_runtime
    files = {
        "plan.md": "先复习集合。",
        "practice.json": '[{"question":"求交集。"}]',
        "source.md": "课堂来源．",
    }
    workspace = {}
    for name, text in files.items():
        path = tmp_path / name
        path.write_text(text, "utf-8")
        workspace[name] = str(path)
    session = agent.create_session(
        "teacher",
        role="teaching_plan",
        files=workspace,
        meta={
            "review": {
                "role": "teaching_review",
                "targets": ["plan.md", "practice.json"],
                "sources": ["source.md"],
            }
        },
    )
    extensions = sdk.sessions[session.id]["extensions"]
    assert any("STC 表达规则" in prompt for prompt in extensions["prompts"])
    assert not extensions["tools"]
    assert [tool["name"] for tool in extensions["reviewer"]["tools"]] == [TOOL_NAME]

    def check(path):
        return {
            "name": TOOL_NAME,
            "result": callback(
                sdk, session, workspace, "tool", TOOL_NAME, parameters={"path": path}
            ),
        }

    def finish(calls):
        return callback(
            sdk,
            session,
            workspace,
            "completion_hook",
            "document_stc/check",
            text="{}",
            tool_calls=calls,
        )

    plan = check("plan.md")
    assert "practice.json" in finish([plan, check("source.md")])["continue"]
    practice = check("practice.json")
    assert [issue["match"] for issue in practice["result"]["details"]["issues"]] == [
        "。"
    ]
    assert finish([plan, practice]) is None
    tutor = agent.create_session("tutor", role="teaching")
    assert not sdk.sessions[tutor.id]["extensions"]["prompts"]
    assert not sdk.sessions[tutor.id]["extensions"]["tools"]
    assert not sdk.sessions[tutor.id]["extensions"]["completion_hooks"]
