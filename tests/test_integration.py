import json
import threading

from config import load_config
from core.context import user_context
from core.plugin import Plugin
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace
from plugins.agent.plugin import AgentPlugin
from plugins.notes import NotesPlugin
from plugins.notes.prompts import NOTE_HEADERS
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from tests.support import FakeLLM
from tests.test_note_worker import WritingAgent


class AgentFixture(Plugin):
    permissions = AgentPlugin.permissions
    id = "agent"
    requires = ("settings",)
    provides = ("agent",)

    def __init__(self):
        self.agent = WritingAgent()

    def setup(self, ctx):
        ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=2)
        ctx.register_service("agent", self.agent)


@user_context("student")
def test_notes_scheduler_publishes_readable_notes_and_preserves_revisions(tmp_path):
    agent = AgentFixture()
    runtime = build_runtime(
        load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml"),
        llm=FakeLLM(),
        plugins=[SettingsPlugin(), agent, ReaderPlugin(), NotesPlugin()],
    )
    source = PhaseWorkspace(tmp_path, "lecture", "prepare").resolve("transcript.jsonl")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(
        json.dumps({"start": 0, "end": 1, "text": "A theorem"}) + "\n", encoding="utf-8"
    )
    runtime.scheduler.create_phase("lecture", "prepare", ())
    completed = threading.Event()

    def observe(event):
        if any(
            phase["class_id"] == "lecture"
            and phase["phase"] == "note"
            and phase["state"] == "completed"
            for phase in event.get("state", {}).get("phases", [])
        ):
            completed.set()

    runtime.bus.on("scheduler.updated", observe)
    runtime.start()
    try:
        settings = runtime.services.require("settings")
        settings.set_many(
            {"notes.chunks_enabled": False, "notes.review_enabled": False}
        )
        notes = runtime.services.require("notes")
        notes.generate("lecture")
        assert completed.wait(3), "Note generation did not complete"
        reader = runtime.services.require("reader")
        documents = reader.list_documents("lecture")
        assert {item["path"] for item in documents["published"]} == set(NOTE_HEADERS)
        for name in NOTE_HEADERS:
            published = (
                runtime.data_dir / "users/student/classes/lecture/phases/note" / name
            )
            assert (
                reader.get_content("lecture", "published", "note", name)["markdown"]
                == published.read_text()
            )
        completed.clear()
        agent.agent.body = "Revised proof"
        notes.generate("lecture", instruction="Revise the proof")
        assert completed.wait(3), "Note revision did not complete"
        for name in NOTE_HEADERS:
            published = (
                runtime.data_dir / "users/student/classes/lecture/phases/note" / name
            )
            assert (
                reader.get_content("lecture", "published", "note", name)["markdown"]
                == published.read_text()
            )
        assert len(agent.agent.prompts) == 2
    finally:
        runtime.stop()
