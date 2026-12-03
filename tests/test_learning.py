from __future__ import annotations

import json
from contextlib import contextmanager

import numpy as np
import pytest

from config import load_config
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.learning.embeddings import (
    BASE_URL,
    MODEL,
    SAVE_ACTION,
    EmbeddingBatch,
    EmbeddingError,
)
from plugins.learning.plugin import LearningPlugin
from plugins.settings import SettingsPlugin
from test_agent import CallbackRuntime, StubLLMPlugin


@contextmanager
def learning(tmp_path):
    sdk = CallbackRuntime()
    sdk.register_role("fixture", "teaching", "Teaching")
    sdk.register_role("fixture", "teaching_plan", "Teaching plan")
    plugin = LearningPlugin()
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=sdk,
        plugins=[SettingsPlugin(), StubLLMPlugin(), AgentPlugin(), plugin],
    )
    runtime.start()
    try:
        yield runtime, sdk, plugin
    finally:
        runtime.stop()


def invoke(sdk, session, name, **parameters):
    return sdk.callback_handler(
        {
            "kind": "tool",
            "name": name,
            "session_id": session.id,
            "role": session.role,
            "arguments": {"parameters": parameters, "workspace": {}},
        }
    )


def assessment(topic, *, level="unfamiliar", evidence="I do not know this method."):
    return {"topic": topic, "level": level, "evidence": evidence}


def configure(runtime, *, endpoint="http://test.local/v1", model="model"):
    result = runtime.ui.dispatch_action(SAVE_ACTION, {BASE_URL: endpoint, MODEL: model})
    assert result.ok, result.message


def search(sdk, session, query, **options):
    result = invoke(sdk, session, "learning_search", query=query, **options)
    assert not result.get("isError"), result["content"]
    return json.loads(result["content"][0]["text"])


def learning_settings(runtime):
    page = "settings:main"
    with navigation_scope(Navigation(page=page, pages=[page])):
        (settings,) = runtime.ui.state()["page_content"][page]
    (section,) = (tab for tab in settings["tabs"] if tab["title"] == "学情")
    return section["blocks"]


def test_suggestions_save_rewritten_evidence_after_confirmation(tmp_path):
    quote = "Me no know binary search."
    evidence = "The student does not know how binary search works."
    with learning(tmp_path) as (runtime, sdk, plugin):
        agent = runtime.services.require("agent")
        ask = agent.create_session(
            "Ask", role="ask_research", student_source=lambda: [quote]
        )
        no_source = agent.create_session("No source", role="ask_instant")
        values = assessment("Binary search", evidence=evidence)
        assert invoke(sdk, no_source, "propose_learning", **values)["isError"]
        copied = {**values, "evidence": quote}
        assert invoke(sdk, ask, "propose_learning", **copied)["isError"]
        assert invoke(sdk, ask, "propose_learning", source_message=2, **values)[
            "isError"
        ]
        for invalid_level in ("unknown", "preferred"):
            invalid = {**values, "level": invalid_level}
            assert invoke(sdk, ask, "propose_learning", **invalid)["isError"]
            assert not runtime.ui.dispatch_action("learning.save", invalid).ok
        for index in range(12):
            result = invoke(
                sdk, ask, "propose_learning", **{**values, "topic": f"Topic {index}"}
            )
            assert not result.get("isError")
        rejected_id, accepted_id = [
            suggestion.id for suggestion in plugin.store.suggestions()[:2]
        ]
        assert len(plugin.store.suggestions()) == 12
        assert search(sdk, ask, "Binary search") == []
        assert runtime.ui.dispatch_action("learning.reject", {"id": rejected_id}).ok

    with learning(tmp_path) as (runtime, sdk, plugin):
        suggestions = plugin.store.suggestions()
        assert rejected_id not in {suggestion.id for suggestion in suggestions}
        assert accepted_id in {suggestion.id for suggestion in suggestions}
        shown = next(
            block
            for block in learning_settings(runtime)
            if block.get("id") == "learning.suggestions"
        )
        shown_text = shown["items"][0]["blocks"][0]["text"]
        assert evidence in shown_text
        assert quote not in shown_text
        assert "不了解" in shown_text
        payload = {"id": accepted_id}
        assert runtime.ui.dispatch_action("learning.accept", payload).ok
        assert not runtime.ui.dispatch_action("learning.accept", payload).ok
        (record,) = plugin.store.records()
        assert record.assessment.topic == "Topic 1"
        assert record.assessment.level == "unfamiliar"
        assert record.assessment.evidence == evidence


def test_suggestion_cannot_overwrite_changed_or_deleted_record(tmp_path):
    quote = "I can use this method without help."
    with learning(tmp_path) as (runtime, sdk, plugin):
        agent = runtime.services.require("agent")
        messages = []
        teaching = agent.create_session(
            "Teaching", role="teaching", student_source=lambda: tuple(messages)
        )
        plan = agent.create_session("Plan", role="teaching_plan")
        evidence = "The student can apply the method independently."
        proposed = assessment("Binary search", level="proficient", evidence=evidence)
        assert invoke(sdk, teaching, "propose_learning", **proposed)["isError"]
        messages.append(quote)
        messages.append("Move on to the next topic.")
        with pytest.raises(KeyError, match="not declared"):
            invoke(sdk, plan, "propose_learning", **proposed)
        assert runtime.ui.dispatch_action(
            "learning.save", assessment("Binary search")
        ).ok
        (record,) = plugin.store.records()
        result = invoke(
            sdk,
            teaching,
            "propose_learning",
            id=record.id,
            source_message=2,
            **proposed,
        )
        suggestion_id = result["details"]["suggestion_id"]
        (suggestion,) = plugin.store.suggestions()
        assert suggestion.prior == record.assessment
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment("Binary search", level="understand"),
                "id": str(record.id),
            },
        ).ok
        assert not runtime.ui.dispatch_action(
            "learning.accept", {"id": suggestion_id}
        ).ok
        (before_remove,) = plugin.store.records()
        assert before_remove.assessment.level == "understand"
        assert runtime.ui.dispatch_action("learning.remove", {"id": record.id}).ok
        assert runtime.ui.dispatch_action(
            "learning.save", assessment("Binary search")
        ).ok
        assert not runtime.ui.dispatch_action(
            "learning.accept", {"id": suggestion_id}
        ).ok
        assert len(plugin.store.suggestions()) == 1
        (replacement,) = plugin.store.records()
        assert replacement.id != record.id
        assert replacement.assessment.level == "unfamiliar"
        assert runtime.ui.dispatch_action("learning.reject", {"id": suggestion_id}).ok
        result = invoke(
            sdk,
            teaching,
            "propose_learning",
            id=replacement.id,
            source_message=2,
            **proposed,
        )
        update_id = result["details"]["suggestion_id"]
        assert runtime.ui.dispatch_action("learning.accept", {"id": update_id}).ok
        (updated,) = plugin.store.records()
        assert updated.id == replacement.id
        assert updated.assessment.level == "proficient"
        assert updated.assessment.evidence == evidence
        assert plugin.store.suggestions() == []


def test_search_ranks_confirmed_records_and_reuses_index(tmp_path, monkeypatch):
    calls = []
    texts = {
        "semantic query": [1.0, 0.0],
        "二分查找": [1.0, 0.0],
        "分部积分": [0.0, 1.0],
        "条件概率": [0.0, 1.0],
    }

    def embed(_config, inputs):
        calls.append(inputs)
        return EmbeddingBatch(
            "response-model",
            np.asarray([texts[text] for text in inputs], dtype=np.float32),
        )

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        configure(runtime)
        agent = runtime.services.require("agent")
        quote = "I cannot use this method yet."
        ask = agent.create_session(
            "Ask", role="ask_instant", student_source=lambda: [quote]
        )
        for topic in ("分部积分", "二分查找", "二分查找"):
            assert runtime.ui.dispatch_action("learning.save", assessment(topic)).ok
        pending = invoke(
            sdk,
            ask,
            "propose_learning",
            **assessment(
                "Pending topic", evidence="The student cannot apply the method yet."
            ),
        )
        assert not pending.get("isError")
        learning_settings(runtime)
        assert calls == []
        assert invoke(sdk, ask, "learning_search", query="semantic query", limit=0)[
            "isError"
        ]
        result = search(sdk, ask, "semantic query", limit=2)
        first, second = result
        assert first["topic"] == second["topic"] == "二分查找"
        assert first["id"] < second["id"]
        assert calls == [["semantic query"], ["分部积分", "二分查找", "二分查找"]]

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        agent = runtime.services.require("agent")
        plan = agent.create_session("Plan", role="teaching_plan")
        calls.clear()
        assert search(sdk, plan, "semantic query", limit=2) == result
        assert calls == [["semantic query"]]
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment(
                    "二分查找",
                    level="proficient",
                    evidence="I can apply it without help.",
                ),
                "id": str(first["id"]),
            },
        ).ok
        calls.clear()
        (updated,) = search(sdk, plan, "semantic query", limit=1)
        assert updated["level"] == "proficient"
        assert updated["evidence"] == "I can apply it without help."
        assert calls == [["semantic query"]]
        assert runtime.ui.dispatch_action("learning.remove", {"id": second["id"]}).ok
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment("条件概率"),
                "id": str(first["id"]),
            },
        ).ok
        calls.clear()
        rows = search(sdk, plan, "semantic query")
        assert [row["topic"] for row in rows] == ["分部积分", "条件概率"]
        assert calls == [["semantic query"], ["条件概率"]]
        calls.clear()
        assert runtime.ui.dispatch_action("learning.rebuild_index").ok
        assert calls == []
        viewed = runtime.ui.dispatch_action(
            "learning.search", {"query": "semantic query"}
        )
        assert viewed.ok and not viewed.refresh
        assert "条件概率" in viewed.data["blocks"][1]["text"]
        assert calls == [["semantic query"], ["分部积分", "条件概率"]]
        cleared = runtime.ui.dispatch_action("learning.search", {"query": " "})
        assert cleared.data == {"blocks": None}
        assert not cleared.refresh


def test_search_reindexes_when_vector_space_changes(tmp_path, monkeypatch):
    calls = []
    response_model = "served-model"
    dimensions = 2

    def embed(config, texts):
        calls.append((config.base_url, config.model, texts))
        vector = [1.0] + [0.0] * (dimensions - 1)
        return EmbeddingBatch(
            response_model, np.asarray([vector] * len(texts), dtype=np.float32)
        )

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        plan = runtime.services.require("agent").create_session(
            "Plan", role="teaching_plan"
        )
        assert runtime.ui.dispatch_action("learning.save", assessment("A topic")).ok
        options = [
            ("http://first.local/v1", "model-1", "served-model", 2),
            ("http://second.local/v1", "model-1", "served-model", 2),
            ("http://second.local/v1", "model-2", "served-model", 2),
            ("http://second.local/v1", "model-2", "alias", 2),
            ("http://second.local/v1", "model-2", "alias", 3),
        ]
        for endpoint, model, response_model, dimensions in options:
            configure(runtime, endpoint=endpoint, model=model)
            calls.clear()
            (row,) = search(sdk, plan, "query")
            assert row["topic"] == "A topic"
            assert calls == [
                (endpoint, model, ["query"]),
                (endpoint, model, ["A topic"]),
            ]


def test_search_failure_does_not_prevent_accept_or_edit(tmp_path, monkeypatch):
    def broken(_config, _texts):
        raise EmbeddingError("向量端点无法访问．")

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", broken)
        agent = runtime.services.require("agent")
        quote = "I can follow the derivation."
        ask = agent.create_session(
            "Ask", role="ask_instant", student_source=lambda: [quote]
        )
        proposed = invoke(
            sdk,
            ask,
            "propose_learning",
            **assessment(
                "Fourier series",
                level="understand",
                evidence="The student can follow the Fourier series derivation.",
            ),
        )
        assert search(sdk, ask, "query") == []
        assert runtime.ui.dispatch_action(
            "learning.accept", {"id": proposed["details"]["suggestion_id"]}
        ).ok
        missing = runtime.ui.dispatch_action("learning.search", {"query": "query"})
        assert not missing.ok and "端点地址和模型 ID" in missing.message
        configure(runtime)
        failed = runtime.ui.dispatch_action("learning.search", {"query": "query"})
        assert not failed.ok and failed.message == "向量端点无法访问．"
        assert "blocks" not in failed.data
        assert invoke(sdk, ask, "learning_search", query="query")["isError"]
        (record,) = plugin.store.records()
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment("Fourier transform"),
                "id": str(record.id),
            },
        ).ok
        (updated,) = plugin.store.records()
        assert updated.assessment.topic == "Fourier transform"


@pytest.mark.parametrize(("response_model", "dimensions"), [("other", 2), ("model", 3)])
def test_search_rejects_inconsistent_vector_spaces(
    tmp_path, monkeypatch, response_model, dimensions
):
    def embed(_config, texts):
        if texts == ["query"]:
            return EmbeddingBatch("model", np.asarray([[1.0, 0.0]], dtype=np.float32))
        return EmbeddingBatch(
            response_model,
            np.asarray([[1.0] + [0.0] * (dimensions - 1)], dtype=np.float32),
        )

    with learning(tmp_path) as (runtime, _sdk, plugin):
        configure(runtime)
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        assert runtime.ui.dispatch_action("learning.save", assessment("A topic")).ok
        failed = runtime.ui.dispatch_action("learning.search", {"query": "query"})
        assert not failed.ok and "模型或维数不一致" in failed.message
