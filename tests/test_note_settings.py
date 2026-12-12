import pytest

from plugins.notes.pipeline import NotesPipeline
from plugins.settings import SettingsService, SettingsStore
from tests.support import plugin_context
from tests.test_note_worker import WritingAgent


def test_notes_settings_save_and_validate_modes(tmp_path):
    settings = SettingsService(SettingsStore(tmp_path / "settings.json"))
    pipeline = NotesPipeline()
    pipeline.setup(
        plugin_context(
            tmp_path, "notes", services={"settings": settings, "agent": WritingAgent()}
        )
    )
    try:
        custom_rules = [
            {
                "name": "直觉补充",
                "type": "extra",
                "condition": "概念较抽象",
                "content": "给出几何直觉",
                "enabled": True,
            }
        ]
        values = {
            "notes.chunks_enabled": False,
            "notes.generation_mode": "abstract",
            "notes.supplement_rules": custom_rules,
            "notes.review_max_rounds": 3,
            "notes.system_prompt": "Writer instructions",
        }
        settings.update_values(values)
        saved = SettingsStore(tmp_path / "settings.json")
        assert {key: saved.get(key) for key in values} == values
        for key, value in [
            ("notes.generation_mode", "detailed"),
            ("notes.supplement_rules", [{"name": "", "type": "fill"}]),
            ("notes.supplement_rules", [{"name": "坏类型", "type": "invalid"}]),
        ]:
            with pytest.raises(ValueError):
                settings.update_values({key: value})
            assert settings.get(key) == values[key]
    finally:
        pipeline.teardown()


def test_note_settings_hide_disabled_subsettings(tmp_path):
    from tests.support import FakeSettings

    settings = FakeSettings()
    pipeline = NotesPipeline()
    pipeline.setup(
        plugin_context(
            tmp_path, "notes", services={"settings": settings, "agent": WritingAgent()}
        )
    )
    try:
        assert settings.specs_map["notes.chunk_seconds"].visible_when == (
            "notes.chunks_enabled",
            (True,),
        )
        assert settings.specs_map["notes.review_max_rounds"].visible_when == (
            "notes.review_enabled",
            (True,),
        )
    finally:
        pipeline.teardown()


def test_note_plan_declares_prepare_output_ownership(note_env):
    pipeline, _, _, _ = note_env
    _, dependencies = pipeline._plan("lecture")
    assert dependencies == ("prepare",)
