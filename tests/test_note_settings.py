import pytest

from core.context import user_context
from core.scheduler import PhaseDep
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
        values = {
            "notes.chunks_enabled": False,
            "notes.generation_mode": "abstract",
            "notes.supplement_level": "none",
            "notes.review_max_rounds": 2,
            "notes.system_prompt": "Writer instructions",
        }
        settings.update_values(values)
        saved = SettingsStore(tmp_path / "settings.json")
        assert {key: settings.get(key) for key in values} == values
        assert saved.to_dict() == {
            key: value
            for key, value in values.items()
            if settings.get_spec(key).scope == "user"
            and value != settings.get_spec(key).default
        }
        for key, value in [
            ("notes.generation_mode", "detailed"),
            ("notes.supplement_level", "mentioned"),
        ]:
            with pytest.raises(ValueError):
                settings.update_values({key: value})
            assert settings.get(key) == values[key]
        key = "notes.supplement_level"
        settings.set(key, "full")
        assert SettingsStore(tmp_path / "settings.json").get(key) == "full"
        settings.set(key, "extend")
        assert not SettingsStore(tmp_path / "settings.json").has(key)
        assert settings.get(key) == "extend"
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


@user_context("student")
def test_note_plan_declares_prepare_output_ownership(note_env):
    pipeline, ctx, _, _ = note_env
    prepare = ctx.scheduler.create_phase("lecture", "prepare", ())
    _, dependencies = pipeline._plan("lecture")
    assert dependencies == (PhaseDep(key=prepare.key),)
