from copy import deepcopy
from pathlib import Path

import pytest

from config import AppConfig
from core.agent_types import IPCMethod
from core.context import user_context
from core.runtime import build_runtime
from plugins.settings import SettingsPlugin

REGISTERED_ROLES = [
    {"id": "default", "title": "Default", "input": ["text"]},
    {"id": "compaction", "title": "Compaction", "input": ["text"]},
    {"id": "note_writer", "title": "Writer", "input": ["text"]},
    {
        "id": "note_assistant",
        "title": "Assistant",
        "input": ["text"],
        "default_selector": "@note_writer",
    },
    {"id": "board_recognition", "title": "Vision", "input": ["text", "image"]},
]


class ConfigurationRuntime:
    """In-memory stand-in for the Bun runtime's configuration surface."""

    def __init__(
        self, directory: Path, *, settings=None, telemetry=None, config=None
    ) -> None:
        self.directory = directory
        self.calls: list[tuple[IPCMethod, dict]] = []
        self.closed = False
        self.role_definitions = deepcopy(REGISTERED_ROLES)
        self.providers = {
            "lecture": {
                "baseUrl": "http://lecture.test/v1",
                "api": "openai-completions",
                "auth": "apiKey",
                "configured": True,
                "models": [
                    {
                        "id": "example",
                        "contextWindow": 32000,
                        "maxTokens": 4096,
                        "input": ["text", "image"],
                        "reasoning": True,
                    }
                ],
            },
            "opencode": {
                "baseUrl": "https://opencode.ai/inference/go/openai/v1",
                "api": "openai-completions",
                "auth": "oauth",
                "configured": False,
                "models": [
                    {
                        "id": "flash",
                        "contextWindow": 200000,
                        "maxTokens": 8000,
                        "input": ["text"],
                        "reasoning": False,
                    }
                ],
            },
        }
        self.selectors = {
            **{
                role["id"]: role.get("default_selector", "@default")
                for role in self.role_definitions
            },
            "default": "lecture/example:high",
            "note_writer": "lecture/example:medium",
            "board_recognition": "lecture/example:off",
        }
        self.discovered = [
            {
                "id": "extra",
                "name": "Extra Model",
                "contextWindow": 100000,
                "maxTokens": 2000,
                "input": ["text", "image"],
                "reasoning": True,
            },
            {
                "id": "plain",
                "contextWindow": 64000,
                "maxTokens": 4000,
                "input": ["text"],
                "reasoning": False,
            },
        ]

    def _resolved(self, role: str) -> dict:
        selector = self.selectors[role]
        seen = set()
        while selector.startswith("@"):
            if selector in seen:
                raise ValueError("Invalid role alias")
            seen.add(selector)
            selector = self.selectors[selector[1:]]
        target, _, level = selector.partition(":")
        provider, _, model = target.partition("/")
        return {"provider": provider, "model": model, "thinkingLevel": level or None}

    def _catalog(self) -> dict:
        providers = []
        for pid, provider in self.providers.items():
            providers.append(
                {
                    "id": pid,
                    "api": provider["api"],
                    "auth": provider["auth"],
                    "baseUrl": provider["baseUrl"],
                    "configured": provider["configured"],
                    "source": "project",
                    "models": [dict(model) for model in provider["models"]],
                }
            )
        roles = {}
        role_errors = {}
        for definition in self.role_definitions:
            role = definition["id"]
            if role not in self.selectors:
                continue
            target = self._resolved(role)
            model = next(
                (
                    row
                    for row in self.providers.get(target["provider"], {}).get(
                        "models", []
                    )
                    if row["id"] == target["model"]
                ),
                None,
            )
            missing = set(definition["input"]) - set(model["input"]) if model else set()
            if model is None:
                error = "No configured model matches the selector."
            elif missing:
                error = (
                    f"Model {target['provider']}/{target['model']} "
                    f"does not support {', '.join(sorted(missing))} input."
                )
            else:
                roles[role] = target
                continue
            role_errors[role] = {"selector": self.selectors[role], "error": error}
        return {
            "providers": providers,
            "role_definitions": deepcopy(self.role_definitions),
            "selectors": dict(self.selectors),
            "roles": roles,
            "role_errors": role_errors,
            "usage": {},
            "definitions": {
                "models": {"providers": deepcopy(self.providers)},
                "roles": dict(self.selectors),
            },
            "definition_schema": {
                "type": "object",
                "properties": {
                    "providers": {
                        "additionalProperties": {
                            "type": "object",
                            "properties": {
                                "models": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "cost": {
                                                "type": "object",
                                                "properties": {
                                                    key: {"type": "number"}
                                                    for key in (
                                                        "input",
                                                        "output",
                                                        "cacheRead",
                                                        "cacheWrite",
                                                    )
                                                },
                                            },
                                        },
                                    },
                                },
                                "modelOverrides": {
                                    "type": "object",
                                    "additionalProperties": {"type": "object"},
                                },
                            },
                        }
                    }
                },
            },
        }

    def list_roles(self):
        return self.role_definitions

    def call(self, method: IPCMethod, **params):
        self.calls.append((method, params))
        if method == IPCMethod.CONFIGURE:
            self.providers = deepcopy(params["models"]["providers"])
            self.selectors = dict(params["roles"])
        elif method == IPCMethod.CATALOG or method == IPCMethod.INFO:
            return self._catalog()
        elif method == IPCMethod.DISCOVER:
            return {"base_url": "", "models": [dict(m) for m in self.discovered]}
        elif method == IPCMethod.PROVIDER_SET:
            if "definition" in params:
                self.providers[params["id"]] = {
                    "configured": False,
                    **deepcopy(params["definition"]),
                }
                return self._catalog()
            provider = self.providers.setdefault(
                params["id"],
                {
                    "models": [],
                    "api": params["api"],
                    "auth": params["auth"],
                    "configured": params["auth"] != "apiKey",
                },
            )
            provider.update(api=params["api"], auth=params["auth"])
            provider["baseUrl"] = params["base_url"]
            if not provider["models"]:
                provider["models"] = [dict(m) for m in self.discovered]
        elif method == IPCMethod.PROVIDER_REMOVE:
            self.providers.pop(params["provider"], None)
        elif method == IPCMethod.MODELS_SET:
            if not params["models"]:
                raise ValueError("至少保留一个模型")
            provider = self.providers[params["provider"]]
            provider["models"] = [dict(m) for m in params["models"]]
        elif method == IPCMethod.ROLE_SET:
            definition = next(
                role for role in self.role_definitions if role["id"] == params["role"]
            )
            target = params["selector"].partition(":")[0]
            if not target.startswith("@"):
                provider, _, model_id = target.partition("/")
                model = next(
                    model
                    for model in self.providers[provider]["models"]
                    if model["id"] == model_id
                )
                missing = set(definition["input"]) - set(model["input"])
                if missing:
                    raise ValueError(
                        f"{params['role']} requires {', '.join(sorted(missing))} input"
                    )
            self.selectors[params["role"]] = params["selector"]
        elif method in (IPCMethod.CREDENTIALS, IPCMethod.IMPORT_CREDENTIALS):
            self.providers[params["provider"]]["configured"] = True
        elif method == IPCMethod.LOGOUT:
            self.providers[params["provider"]]["configured"] = False
        return self._catalog()

    def close(self):
        self.closed = True


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    from plugins.llm_core import plugin as llm_plugin

    monkeypatch.setattr(llm_plugin, "RuntimeClient", ConfigurationRuntime)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path),
        plugins=[SettingsPlugin(), llm_plugin.LLMPlugin()],
    )
    runtime.start()
    try:
        with user_context("catalog-owner"):
            yield runtime.services.require("llm")
    finally:
        runtime.stop()


def test_provider_model_changes_preserve_definition(catalog):
    model = {
        "id": "example",
        "input": ["text", "image"],
        "maxTokens": 7000,
        "cost": {"input": 2, "output": 3},
    }
    catalog.set_models("lecture", [model])
    saved = catalog.named_provider("lecture")
    assert saved["models"] == [model]
    catalog.set_provider(
        "lecture",
        base_url="http://changed.test/v1/",
        models=[model],
        api="openai-completions",
        auth="apiKey",
    )
    saved = catalog.named_provider("lecture")
    assert saved["baseUrl"] == "http://changed.test/v1"
    assert saved["models"] == [model]


def test_assistant_selection_survives_writer_changes(catalog):
    initial = catalog.catalog()
    assert initial["selectors"]["note_assistant"] == "@note_writer"
    assert initial["roles"]["note_assistant"] == initial["roles"]["note_writer"]
    catalog.set_role("note_assistant", "lecture/example:off")
    catalog.set_role("note_writer", "lecture/example:high")
    edited = catalog.catalog()
    assert edited["roles"]["note_assistant"]["thinkingLevel"] == "off"
    assert edited["roles"]["note_writer"]["thinkingLevel"] == "high"


def test_role_capabilities_and_credentials(catalog):
    catalog.set_models(
        "lecture",
        [
            {"id": "text-only", "input": ["text"]},
            {"id": "vision", "input": ["text", "image"]},
        ],
    )
    with pytest.raises(ValueError):
        catalog.set_role("board_recognition", "lecture/text-only")
    catalog.set_role("board_recognition", "lecture/vision")
    assert catalog.catalog()["selectors"]["board_recognition"] == "lecture/vision"
    catalog.set_credentials("lecture", "key")
    assert catalog.named_provider("lecture")["configured"] is True
    catalog.delete_credentials("lecture")
    assert catalog.named_provider("lecture")["configured"] is False
    with pytest.raises(ValueError):
        catalog.set_models("lecture", [])


def test_discovery_and_provider_deletion(catalog):
    discovered = catalog.discover("lecture")["models"]
    assert {model["id"] for model in discovered} == {"extra", "plain"}
    catalog.set_provider(
        "temporary",
        base_url="http://temporary.test/v1",
        api="openai-completions",
        auth="none",
    )
    assert catalog.named_provider("temporary")["baseUrl"] == "http://temporary.test/v1"
    catalog.remove_provider("temporary")
    assert "temporary" not in {item["id"] for item in catalog.catalog()["providers"]}


def test_configuration_preserves_complete_definitions(catalog):
    definitions = deepcopy(catalog.catalog()["definitions"])
    provider = definitions["models"]["providers"]["lecture"]
    provider.update(
        headers={"X-Route": "lecture"},
        compat={"extraBody": {"nested": {"enabled": True}}},
        modelOverrides={"example": {"maxTokens": 6000}},
        extensions={"route": {"enabled": True}},
    )
    provider["models"][0].update(
        cost={"input": 1, "output": 2, "cacheRead": 0.1, "cacheWrite": 0.2},
        thinking={"mode": "effort", "efforts": ["low", "high"]},
        headers={"X-Model": "example"},
        compat={"supportsDeveloperRole": False},
        supportsTools=True,
    )
    definitions["roles"]["compaction"] = "@note_writer"
    saved = catalog.configure(**definitions)
    assert saved["definitions"] == definitions
    assert saved["roles"]["compaction"] == saved["roles"]["note_writer"]
    assert catalog._runtime().calls[-2:] == [
        (IPCMethod.CONFIGURE, definitions),
        (IPCMethod.CATALOG, {"editing": True}),
    ]
    catalog.set_provider("lecture", headers={"X-Route": "updated"})
    expected = deepcopy(definitions)
    expected["models"]["providers"]["lecture"]["headers"] = {"X-Route": "updated"}
    assert catalog.catalog()["definitions"] == expected
