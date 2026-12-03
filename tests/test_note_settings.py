from test_agent import StubLLMPlugin

from agent_runtime.client import RuntimeClient
from config import load_config
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin, SettingsStore


def test_notes_settings_form_saves_changes(tmp_path):
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=RuntimeClient(tmp_path),
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
        ],
    )
    runtime.start()
    try:
        settings = runtime.services.require("settings")
        settings.set("notes.chunks_enabled", False)
        settings.set("notes.on_stop", "skip")
        with navigation_scope(
            Navigation(page="settings:main", pages=["settings:main"])
        ):
            blocks = runtime.ui.state()["page_content"]["settings:main"]
        (group,) = (tab for tab in blocks[0]["tabs"] if tab["title"] == "笔记")
        (form,) = group["blocks"]
        fields = {field["name"]: field for field in form["fields"]}
        assert fields["notes.chunks_enabled"]["value"] is False
        assert fields["notes.on_stop"]["value"] == "skip"
        assert fields["notes.generation_mode"]["options"] == ["default", "abstract"]
        assert fields["notes.supplement_level"]["value"] == "none"
        assert fields["notes.supplement_level"]["options"] == ["none", "extend", "full"]

        values = {
            "notes.chunks_enabled": True,
            "notes.on_stop": "direct",
            "notes.review_max_rounds": 3,
            "notes.generation_mode": "abstract",
            "notes.supplement_level": "extend",
            "notes.chunk_system_prompt": "Chunk instructions",
            "notes.system_prompt": "Writer instructions",
            "notes.reviewer_prompt": "Review instructions",
        }
        assert values.keys() <= fields.keys()
        result = runtime.ui.dispatch_action(
            form["submit"]["action"], {"values": values}
        )
        assert result.ok, result.message
        saved = SettingsStore(tmp_path / "settings.json")
        for key, value in values.items():
            assert saved.get(key) == value

        for mode in ("summary", "detailed"):
            assert not runtime.ui.dispatch_action(
                "notes.set_generation_mode", {"generation_mode": mode}
            ).ok
            assert not runtime.ui.dispatch_action(
                form["submit"]["action"], {"values": {"notes.generation_mode": mode}}
            ).ok
        assert (
            SettingsStore(tmp_path / "settings.json").get("notes.generation_mode")
            == "abstract"
        )
        result = runtime.ui.dispatch_action(
            form["submit"]["action"],
            {"values": {"notes.supplement_level": "mentioned"}},
        )
        assert not result.ok
        assert (
            SettingsStore(tmp_path / "settings.json").get("notes.supplement_level")
            == "extend"
        )

        result = runtime.ui.dispatch_action(
            "notes.set_supplement_level", {"supplement_level": "full"}
        )
        assert result.ok, result.message
        result = runtime.ui.dispatch_action(
            "notes.set_supplement_level", {"supplement_level": "mentioned"}
        )
        assert not result.ok
        assert (
            SettingsStore(tmp_path / "settings.json").get("notes.supplement_level")
            == "full"
        )
    finally:
        runtime.stop()
