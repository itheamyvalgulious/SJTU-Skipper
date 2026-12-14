from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin
from core.scheduler import TaskState

from .pipeline import NotesPipeline
from .types import NotePublication


class NotesService:
    def __init__(self, pipeline):
        self.pipeline = pipeline

    @property
    def busy(self):
        return any(
            p.phase == "note" and p.state != TaskState.COMPLETED
            for p in self.pipeline.ctx.scheduler.snapshot().phases
        )

    def generate(self, class_id, instruction=None):
        return self.pipeline.generate(class_id, instruction)

    def chunk_group(self, index, start, end, context_start, reads, dependencies):
        return self.pipeline.chunk_group(
            index, start, end, context_start, reads, dependencies
        )

    def live_step(self, meta, stt, vlm):
        return self.pipeline.live_step(meta, stt, vlm)

    def status(self, class_id=None):
        return self.pipeline.status(class_id)

    def stop(self, class_id):
        return self.pipeline.stop(class_id)

    def source_path(self, class_id):
        return self.pipeline.source_path(class_id)

    def note_files(self, kind=NotePublication.FINAL):
        return self.pipeline.note_files(kind)


class NotesPlugin(Plugin):
    id = "notes"
    permissions = (PermissionSpec("notes.generate", "生成笔记", Decision.ALLOW),)
    requires = ("settings", "agent", "reader")
    optional_requires = ("input", "stt", "vlm", "telemetry")
    provides = ("notes",)

    def setup(self, ctx):
        self.telemetry = ctx.service("telemetry")
        scope = (
            self.telemetry.scope("sjtu_skipper.notes", owner=self.id)
            if self.telemetry
            else None
        )
        self.pipeline = NotesPipeline()
        self.pipeline.setup(ctx, telemetry_scope=scope)
        ctx.register_service(self.id, NotesService(self.pipeline))

    def teardown(self):
        self.pipeline.teardown()
        if self.telemetry is not None:
            self.telemetry.unregister_owner(self.id)
