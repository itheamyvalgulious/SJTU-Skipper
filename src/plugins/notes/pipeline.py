from __future__ import annotations

import json
import threading

from core.agent_types import AgentEventType, AgentToolName
from core.class_material import collect_material, read_log, render
from core.context import require_user_id, user_context
from core.scheduler import (
    FileSpec,
    PhaseDep,
    PhaseWorkspace,
    StepContext,
    StepGroupSpec,
    StepSpec,
    TaskState,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace
from plugins.prepare.streams import material_text, visual_only_state

from .diagrams import Diagrams, diagram_extension
from .frames import frame_extension
from .prompts import (
    ASSISTANT,
    CHUNK,
    CHUNK_SYSTEM,
    DIAGRAM_REVIEW,
    DIAGRAM_WRITER,
    DIAGRAMS_DISABLED_REVIEW,
    DIAGRAMS_DISABLED_WRITER,
    LABELS,
    MODE_LABELS,
    NOTE_HEADERS,
    REVIEW,
    REVIEW_SYSTEM,
    STRUCTURE,
    SUPPLEMENT_LABELS,
    SYSTEM,
    WRITER,
    SupplementLevel,
    adapt_prompt_for_visual_only,
    note_scope,
    supplement_scope,
)
from .types import GenerationState, NoteMode, NotePublication


class NotesPipeline:
    id = "notes"

    def setup(self, ctx, *, telemetry_scope=None):
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.agent = ctx.require("agent")
        self._lock = threading.RLock()
        self._active: dict[str, tuple[str, str]] = {}
        self._diagrams: dict[str, Diagrams] = {}
        self._closed = False
        self._live_condition = threading.Condition()
        self._live_progress = {}
        self._live_reports = {}
        for event in ("stt.updated", "vlm.updated"):
            ctx.events.on(event, self._on_live_material)
        ctx.llm.register_role(self.id, "note_chunk", "分段笔记")
        ctx.llm.register_role(self.id, "note_writer", "笔记写作")
        ctx.llm.register_role(
            self.id, "note_assistant", "笔记写作助手", default_selector="@note_writer"
        )
        ctx.llm.register_role(self.id, "note_review", "笔记审阅")
        self.agent.register_extension(self.id, frame_extension(ctx))
        self.agent.register_extension(self.id, diagram_extension(self._diagrams.get))
        for key, default, kind, label, options, section, order in (
            (
                "chunks_enabled",
                True,
                SettingType.BOOL,
                "生成分段笔记",
                (),
                "分段笔记",
                0,
            ),
            (
                "chunk_seconds",
                600,
                SettingType.INT,
                "分段时长（秒）",
                (),
                "分段笔记",
                10,
            ),
            (
                "overlap_seconds",
                60,
                SettingType.INT,
                "前文时长（秒）",
                (),
                "分段笔记",
                20,
            ),
            (
                "review_enabled",
                True,
                SettingType.BOOL,
                "审阅完整笔记",
                (),
                "笔记审阅",
                200,
            ),
            (
                "review_max_rounds",
                10,
                SettingType.INT,
                "审阅轮数上限（1–10，默认 10）",
                (),
                "笔记审阅",
                210,
            ),
            (
                "chunk_system_prompt",
                CHUNK_SYSTEM,
                SettingType.TEXT,
                "分段笔记提示词",
                (),
                "分段笔记",
                30,
            ),
            (
                "generation_mode",
                NoteMode.DEFAULT,
                SettingType.SELECT,
                "笔记生成模式",
                tuple(MODE_LABELS.items()),
                "完整笔记",
                100,
            ),
            (
                "diagrams_enabled",
                True,
                SettingType.BOOL,
                "生成 TikZ 示意图",
                (),
                "完整笔记",
                105,
            ),
            (
                "supplement_level",
                SupplementLevel.EXTEND,
                SettingType.SELECT,
                "课外补充范围",
                tuple(SUPPLEMENT_LABELS.items()),
                "完整笔记",
                110,
            ),
            (
                "max_subagents",
                7,
                SettingType.INT,
                "写作助手并发上限",
                (),
                "完整笔记",
                115,
            ),
            (
                "system_prompt",
                SYSTEM,
                SettingType.TEXT,
                "完整笔记提示词",
                (),
                "完整笔记",
                120,
            ),
            (
                "reviewer_prompt",
                REVIEW_SYSTEM,
                SettingType.TEXT,
                "笔记审阅提示词",
                (),
                "笔记审阅",
                220,
            ),
        ):
            self.settings.register(
                SettingsSpec(
                    key=f"notes.{key}",
                    default=default,
                    type=kind,
                    label=label,
                    group="笔记",
                    options=options,
                    section=section,
                    order=order,
                    scope="server"
                    if key in ("max_subagents", "review_max_rounds")
                    else "user",
                    visible_when=("notes.chunks_enabled", (True,))
                    if key
                    in ("chunk_seconds", "overlap_seconds", "chunk_system_prompt")
                    else ("notes.review_enabled", (True,))
                    if key in ("review_max_rounds", "reviewer_prompt")
                    else None,
                )
            )
        ctx.scheduler.register_phase_factory(
            "note",
            lambda record: self._plan(
                record.class_id,
                record.meta.get("instruction"),
            )[0],
        )

    def setting(self, key):
        return self.settings.get(key)

    def _phase(self, class_id, phase):
        return next(
            (
                p
                for p in self.ctx.scheduler.snapshot().phases
                if p.class_id == class_id and p.phase == phase
            ),
            None,
        )

    def _plan(
        self,
        class_id: str,
        instruction: str | None = None,
    ):
        with self._lock:
            if self._closed:
                raise RuntimeError("Notes service is closed")
            prepare = self._phase(class_id, "prepare")
            if (
                prepare is None
                or prepare.meta.get("cancelled")
                or prepare.meta.get("failed")
            ):
                prepare = None
            if prepare is None or not prepare.groups:
                prepare_root = PhaseWorkspace(self.ctx.data_dir, class_id, "prepare")
                chunk_paths = {
                    name
                    for name in prepare_root.list_files()
                    if name.startswith("chunks/")
                    and name.rsplit("/", 1)[-1] in NOTE_HEADERS
                }
            else:
                chunk_paths = {
                    name
                    for group in prepare.groups
                    for step in group.steps
                    for name in step.writes
                    if name == "chunks"
                    or (
                        name.startswith("chunks/")
                        and name.rsplit("/", 1)[-1] in NOTE_HEADERS
                    )
                }
            material_reads = (
                FileSpec(phase="prepare", path="transcript.jsonl"),
                FileSpec(phase="prepare", path="visual.jsonl"),
            )
            source = StepGroupSpec(
                "source",
                (
                    StepSpec(
                        "source",
                        self._source,
                        reads=material_reads,
                        writes=("lecture_source.md",),
                    ),
                ),
            )
            writer_reads = [
                FileSpec(phase="note", path="lecture_source.md"),
                FileSpec(phase="note", path="tikz-graphs"),
                *material_reads,
                FileSpec(phase="prepare", path="stream_status.json"),
            ]
            writer_reads.extend(
                FileSpec(phase="prepare", path=name) for name in sorted(chunk_paths)
            )
            writer_reads.extend(
                FileSpec(phase="note", path=name) for name in NOTE_HEADERS
            )

            def writer_quota(ctx: StepContext) -> dict[str, int]:
                for pool in self.ctx.scheduler.list_pools():
                    if pool["id"] == "llm":
                        limit = max(0, int(self.setting("notes.max_subagents")))
                        return {"llm": 1 + min(pool["limit"] - 1, limit)}
                return {"llm": 1}

            def write(ctx):
                self._final(ctx, instruction)

            writer = StepGroupSpec(
                "write",
                (
                    StepSpec(
                        "write",
                        write,
                        reads=tuple(writer_reads),
                        writes=("tikz-graphs", *NOTE_HEADERS),
                        quota_fn=writer_quota,
                    ),
                ),
                depends_on=("source",),
            )
            dependencies = (PhaseDep(key=prepare.key),) if prepare is not None else ()
            return [source, writer], dependencies

    def chunk_group(self, index, start, end, context_start, reads, dependencies):
        step_id = f"chunk_note_{index:04d}"

        def run(ctx):
            duration = end - start if end is not None else None
            ctx.report_progress(0, duration, "seconds")
            records = self._material(ctx, reads)
            self._chunk(ctx, index, start, end, context_start, records)
            if not ctx.is_cancelled() and duration is not None:
                ctx.report_progress(duration, duration, "seconds")

        return StepGroupSpec(
            step_id,
            (
                StepSpec(
                    step_id,
                    run,
                    reads=tuple(reads),
                    writes=(
                        *(f"chunks/{index:04d}/{name}" for name in NOTE_HEADERS),
                        f"chunks/{index:04d}/interval.json",
                    ),
                    quota_fn=lambda ctx: {"llm": 1},
                    meta={"start": start, "end": end, "context_start": context_start},
                ),
            ),
            depends_on=tuple(dependencies),
        )

    def _on_live_material(self, event):
        uid = event.get("user_id")
        if not uid:
            return
        live_key = (uid, event.get("class_id"))
        with self._live_condition:
            progress = self._live_progress.get(live_key)
            stream = str(event.type).split(".", 1)[0]
            if progress is None or stream not in progress:
                return
            current = progress[stream]
            current[0] = max(current[0], float(event.get("end", 0)))
            current[1] = current[1] or bool(event.get("final", False))
            self._live_condition.notify_all()
            report = self._live_reports.get(live_key)
            if report is not None:
                ctx, completed = report
                ctx.report_progress(
                    completed, max(value[0] for value in progress.values()), "seconds"
                )

    def live_step(self, meta, stt, vlm):
        class_id = meta["class_id"]
        uid = meta["user_id"]
        streams = tuple(
            name
            for name, service in (("stt", stt), ("vlm", vlm))
            if service is not None
        )
        with self._live_condition:
            self._live_progress[(uid, class_id)] = {
                name: [0.0, False] for name in streams
            }

        def run(ctx):
            with user_context(ctx.user_id):
                self._live(ctx, meta)

        return StepSpec(
            "live_notes",
            run,
            writes=("chunks",),
            quota_fn=lambda ctx: {"llm": 1},
        )

    def _live(self, ctx, meta):
        seconds = max(
            1.0,
            float(meta.get("notes_chunk_seconds", self.setting("notes.chunk_seconds"))),
        )
        overlap = max(
            0.0,
            float(
                meta.get("notes_overlap_seconds", self.setting("notes.overlap_seconds"))
            ),
        )
        published = PhaseWorkspace(self.ctx.data_dir, ctx.class_id, ctx.phase)
        index = 0
        with self._live_condition:
            self._live_reports[(ctx.user_id, ctx.class_id)] = (ctx, 0.0)
            progress = self._live_progress[(ctx.user_id, ctx.class_id)]
            received = max((value[0] for value in progress.values()), default=0.0)
            ctx.report_progress(0, received, "seconds")

        def wake():
            with self._live_condition:
                self._live_condition.notify_all()

        remove_cancel = ctx.on_cancel(wake)
        try:
            while not ctx.is_cancelled():
                with self._live_condition:
                    progress = self._live_progress[(ctx.user_id, ctx.class_id)]
                    boundary = (index + 1) * seconds

                    def ready(progress=progress, boundary=boundary):
                        return (
                            ctx.is_cancelled()
                            or self._closed
                            or all(
                                done or received >= boundary
                                for received, done in progress.values()
                            )
                        )

                    self._live_condition.wait_for(ready)
                    if ctx.is_cancelled() or self._closed:
                        return
                    final = all(value[1] for value in progress.values())
                    end = (
                        max((value[0] for value in progress.values()), default=0.0)
                        if final
                        else boundary
                    )
                start = index * seconds
                if end <= start:
                    return
                finish = min(boundary, end)
                names = tuple(f"chunks/{index:04d}/{name}" for name in NOTE_HEADERS)
                if not all(published.resolve(name).is_file() for name in names):
                    records = collect_material(self.ctx, ctx.class_id)
                    self._chunk(
                        ctx, index, start, finish, max(0, start - overlap), records
                    )
                    if ctx.is_cancelled():
                        return
                    ctx.workspace.commit((*names, f"chunks/{index:04d}/interval.json"))
                    self.ctx.events.emit(
                        "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
                    )
                index += 1
                with self._live_condition:
                    self._live_reports[(ctx.user_id, ctx.class_id)] = (ctx, finish)
                    received = max(
                        (value[0] for value in progress.values()), default=0.0
                    )
                    ctx.report_progress(finish, received, "seconds")
                if final and finish >= end:
                    return
        finally:
            remove_cancel()
            with self._live_condition:
                self._live_progress.pop((ctx.user_id, ctx.class_id), None)
                self._live_reports.pop((ctx.user_id, ctx.class_id), None)

    @staticmethod
    def _material(ctx, reads):
        records = []
        for spec in reads:
            stream = (
                "visual"
                if spec.path.startswith("vlm/") or spec.path == "visual.jsonl"
                else "transcript"
            )
            for row in read_log(ctx.workspace.read_path(spec)):
                text = material_text(row)
                if text.strip():
                    records.append(
                        {**row, "text": text, "stream": stream, "origin": ctx.class_id}
                    )
        records.sort(key=lambda row: (float(row.get("start") or 0), row["stream"]))
        return records

    def generate(self, class_id, instruction=None):
        with self._lock:
            groups, depends_on = self._plan(class_id, instruction)
            record = self.ctx.scheduler.create_phase(
                class_id,
                "note",
                groups,
                depends_on=depends_on,
                replace_completed=True,
                meta={"title": "完整笔记", "instruction": instruction},
            )
        return {"ok": True, "phase": record.model_dump()}

    def _source(self, ctx: StepContext):
        records = self._material(ctx, ctx.workspace.reads)
        if not records:
            raise RuntimeError("No lecture material is available")
        parts = ()
        media = self.ctx.service("input")
        if media is not None:
            try:
                meta = media.get_class(ctx.class_id, resolve_media=False)
                if meta.get("mode") == "live":
                    media.recording_path(ctx.class_id, 1)
                    parts = ({"start": 0, "end": float("inf")},)
                else:
                    parts = meta.get("parts", ())
            except (KeyError, OSError, ValueError):
                # Material remains usable without local recording metadata.
                pass
        ctx.workspace.path("lecture_source.md").write_text(
            render(records, parts=parts), encoding="utf-8"
        )

    def _run_agent(
        self,
        ctx: StepContext,
        workspace: FileWorkspace,
        role: str,
        system: str,
        prompt: str,
        review=None,
        diagrams: Diagrams | None = None,
        *,
        assistant: dict[str, str | int] | None = None,
    ):
        with self._lock:
            if self._closed or ctx.is_cancelled():
                raise RuntimeError("Note generation cancelled")
            arguments = {
                "name": f"{ctx.class_id}-{ctx.step_id}",
                "class_id": ctx.class_id,
                "workspace": workspace,
                "role": role,
                "system_prompt": system,
                "tools": list(AgentToolName),
                "meta": {
                    "phase": ctx.phase,
                    "step_id": ctx.step_id,
                    **({"review": review} if review else {}),
                    **({"assistant": assistant} if assistant else {}),
                },
            }
            session = self.agent.create_session(**arguments)
            self._active[session.id] = (ctx.user_id, str(ctx.class_id))
            if diagrams is not None:
                self._diagrams[session.id] = diagrams

        def cancel():
            with user_context(ctx.user_id):
                self.agent.cancel(session.id)

        remove_cancel = ctx.on_cancel(cancel)

        def on_event(event):
            if ctx.is_cancelled():
                cancel()
            if event.type == AgentEventType.FILE:
                if diagrams is not None:
                    diagrams.changed(event.data["file"])
                self.ctx.events.emit(
                    "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
                )

        try:
            result = self.agent.run(session.id, prompt, on_event=on_event)
            if self._closed or ctx.is_cancelled():
                raise RuntimeError("Note generation cancelled")
            if result.error:
                raise RuntimeError(result.error)
            if review and not result.review_passed:
                raise RuntimeError("The saved notes do not have a passing review")
        finally:
            remove_cancel()
            with self._lock:
                self._active.pop(session.id, None)
                self._diagrams.pop(session.id, None)
            if diagrams is not None:
                diagrams.close()
            self.agent.close(session.id)

    def _chunk(self, ctx, index, start, end, context_start, records):
        open_end = end is None
        if open_end:
            end = max(
                (float(row.get("end") or row.get("start") or 0) for row in records),
                default=0,
            )
        core, context = [], []
        for row in records:
            lo = float(row.get("start") or 0)
            hi = float(row.get("end") or lo)
            if start <= lo and (open_end or lo < end):
                core.append(row)
            elif lo < start and hi > context_start:
                context.append(row)
        files = {}
        for name, content in (
            (
                "lecture_source.md",
                render(
                    sorted(core + context, key=lambda row: float(row.get("start") or 0))
                ),
            ),
            ("source.md", render(core)),
            ("context.md", render(context)),
        ):
            files[name] = ctx.workspace.path(name)
            files[name].write_text(content, encoding="utf-8")
        readonly = tuple(files)
        directory = ctx.workspace.path(f"chunks/{index:04d}")
        directory.mkdir(parents=True, exist_ok=True)
        for name, header in NOTE_HEADERS.items():
            files[name] = directory / name
            files[name].write_text(header, encoding="utf-8")
        (directory / "interval.json").write_text(
            json.dumps({"start": start, "end": end}), encoding="utf-8"
        )
        if core:
            chunk_visual_only = not any(
                row.get("stream") == "transcript" for row in core
            )
            self._run_agent(
                ctx,
                FileWorkspace(files, readonly=readonly),
                "note_chunk",
                adapt_prompt_for_visual_only(
                    str(self.setting("notes.chunk_system_prompt")), chunk_visual_only
                ),
                CHUNK,
            )
            self._validate(files)

    def _final(self, ctx: StepContext, instruction: str | None):
        ctx.workspace.persist_draft((*NOTE_HEADERS, "tikz-graphs"))
        files = {"lecture_source.md": ctx.workspace.path("lecture_source.md")}
        index = []
        chunk_root = ctx.workspace.path("chunks", phase="prepare")
        for path in sorted(chunk_root.glob("*/*.md")):
            if path.name not in NOTE_HEADERS or not path.is_file(follow_symlinks=False):
                continue
            logical = "chunks/" + path.relative_to(chunk_root).as_posix()
            files[logical] = path
            index.append(logical)
        files["index.md"] = ctx.workspace.path("index.md")
        files["index.md"].write_text("\n".join(index), encoding="utf-8")
        readonly = tuple(files)
        for name, header in NOTE_HEADERS.items():
            files[name] = ctx.workspace.path(name)
            if not files[name].is_file():
                files[name].write_text(header, encoding="utf-8")
        diagrams = Diagrams(
            ctx,
            lambda: self.ctx.events.emit(
                "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
            ),
        )
        files["tikz-graphs/*.tex"] = diagrams.root
        prepare = ctx.workspace.path("stream_status.json", phase="prepare").parent
        visual_only, _ = visual_only_state(prepare)
        scope = note_scope(str(self.setting("notes.generation_mode")))
        supplement = supplement_scope(str(self.setting("notes.supplement_level")))
        requirements = f"{scope}\n\n{supplement}"
        diagrams_enabled = bool(self.setting("notes.diagrams_enabled"))
        writer_diagram = DIAGRAM_WRITER if diagrams_enabled else DIAGRAMS_DISABLED_WRITER
        review_diagram = DIAGRAM_REVIEW if diagrams_enabled else DIAGRAMS_DISABLED_REVIEW
        assistant: dict[str, str | int] | None = None
        limit = ctx.quota["llm"] - 1
        if limit > 0:
            assistant = {
                "role": "note_assistant",
                "limit": limit,
                "system": adapt_prompt_for_visual_only(
                    f"{ASSISTANT}\n\n{STRUCTURE}\n\n{requirements}\n\n{writer_diagram}",
                    visual_only,
                ),
            }
        review = None
        if self.setting("notes.review_enabled"):
            limit = int(self.setting("notes.review_max_rounds"))
            review = {
                "prompt": REVIEW,
                "role": "note_review",
                "system": adapt_prompt_for_visual_only(
                    f"{self.setting('notes.reviewer_prompt')}\n\n{requirements}\n\n{review_diagram}",
                    visual_only,
                ),
                "maxRounds": limit if 1 <= limit <= 10 else 10,
                "requireApproval": True,
                "targets": list(NOTE_HEADERS),
                "sources": ["lecture_source.md"],
            }
        prompt = f"{instruction}\n\n{WRITER}" if instruction else WRITER
        if review:
            prompt += (
                "\n保存文稿后调用 request_review．每次修改后再次调用，直到审阅通过．"
            )
        self._run_agent(
            ctx,
            FileWorkspace(files, readonly=readonly),
            "note_writer",
            adapt_prompt_for_visual_only(
                f"{self.setting('notes.system_prompt')}\n\n{requirements}\n\n{writer_diagram}",
                visual_only,
            ),
            prompt,
            review,
            diagrams,
            assistant=assistant,
        )
        self._validate(files)
        diagrams.finish()
        self.ctx.events.emit(
            "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
        )

    @staticmethod
    def _validate(files):
        if not any(
            any(
                line.strip() and not line.lstrip().startswith("#")
                for line in files[name].read_text("utf-8").splitlines()
            )
            for name in NOTE_HEADERS
        ):
            raise RuntimeError("The note agent produced no body text")

    def status(self, class_id=None):
        phase = self._phase(class_id, "note") if class_id else None
        return {
            "generation_state": GenerationState.GENERATING
            if phase and phase.state != TaskState.COMPLETED
            else GenerationState.FINISHED
            if phase
            else GenerationState.NOT_STARTED,
            "phase": phase.model_dump() if phase else None,
        }

    def stop(self, class_id):
        # The prepare phase owns chunk writers, even for the same class.
        self.ctx.scheduler.cancel_phase(class_id, "note", user_id=require_user_id())
        return {"ok": True}

    def source_path(self, class_id):
        path = PhaseWorkspace(self.ctx.data_dir, class_id, "note").resolve(
            "lecture_source.md"
        )
        return (
            path
            if path.is_file(follow_symlinks=False)
            and path.resolve()
            == self.ctx.data_dir.resolve() / path.relative_to(self.ctx.data_dir)
            else None
        )

    @staticmethod
    def note_files(kind=NotePublication.FINAL):
        prefix = "chunk_note" if kind == NotePublication.CHUNK else "note"
        return {key: (f"{prefix}_{key}.md", label) for key, label in LABELS.items()}

    def teardown(self):
        with self._lock:
            self._closed = True
            sessions = tuple(self._active.items())
        self.agent.unregister_extensions(self.id)
        with self._live_condition:
            self._live_condition.notify_all()
        for session, (uid, _) in sessions:
            with user_context(uid):
                self.agent.cancel(session)
