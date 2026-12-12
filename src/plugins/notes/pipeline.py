from __future__ import annotations

from core.plugin import ServiceRegistry

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from uuid import uuid4

from core.agent_types import AgentEventType, AgentToolName, IPCMethod
from core.class_material import collect_material, read_log, render
from core.context import get_current_user_id, require_user_id, user_context
from core.quota import QuotaExceededError
from core.scheduler import (
    FileSpec,
    PhaseWorkspace,
    StepContext,
    StepGroupSpec,
    StepSpec,
    TaskState,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace

from .prompts import (
    CHUNK,
    CHUNK_SYSTEM,
    LABELS,
    MODE_LABELS,
    NOTE_HEADERS,
    REVIEW,
    REVIEW_SYSTEM,
    SUPPLEMENT_LABELS,
    SYSTEM,
    WRITER,
    SupplementLevel,
    adapt_prompt_for_visual_only,
    note_scope,
    supplement_scope,
)
from .types import GenerationState, NoteMode, NotePublication
from .v2_pipeline import (
    ASSESS_SYSTEM_PROMPT,
    DRAFT_PROMPT,
    EDIT_PROMPT_TEMPLATE,
    OUTLINE_PROMPT,
    SUPPLEMENT_WRITE_SYSTEM_PROMPT,
    V2_REVIEW_SYSTEM_PROMPT,
    assemble_supplemented_markdown,
    block_overlap_context,
    build_assess_windows,
    extract_json_payload,
    format_supplement_snippet,
    initial_pipeline_nodes,
    normalize_assessment_items,
    normalize_outline,
    parse_draft_blocks,
    parse_review_report,
    query_learning_mastery_for_blocks,
    render_outline_markdown,
    repair_marker_syntax,
    strip_internal_block_comments,
    strip_premature_supplement_markers,
)


class NotesPipeline:
    id = "notes"

    def setup(self, ctx, *, telemetry_scope=None):
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.agent = ctx.require("agent")
        self._lock = threading.RLock()
        self._active: dict[str, tuple[str, str]] = {}
        self._llm_requests: set[str] = set()
        self._closed = False
        self._live_condition = threading.Condition()
        self._live_progress = {}
        self._live_reports = {}
        for event in ("stt.updated", "vlm.updated"):
            ctx.events.on(event, self._on_live_material)
        for role, title in (
            ("note_chunk", "分段笔记"),
            ("note_writer", "笔记写作"),
            ("note_review", "笔记审阅"),
            ("supplement_assess", "补充评估"),
            ("supplement_write", "补充写作"),
        ):
            ctx.llm.register_role(self.id, role, title)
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
                "chunk_system_prompt",
                CHUNK_SYSTEM,
                SettingType.TEXT,
                "分段笔记提示词",
                (),
                "分段笔记",
                30,
            ),
            (
                "pipeline_v2_enabled",
                True,
                SettingType.BOOL,
                "启用 7 步结构化补充管线",
                (),
                "完整笔记",
                95,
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
                "supplement_level",
                SupplementLevel.NONE,
                SettingType.SELECT,
                "课外补充范围",
                tuple(SUPPLEMENT_LABELS.items()),
                "完整笔记",
                110,
            ),
            (
                "assess_window_blocks",
                4,
                SettingType.INT,
                "补充评估窗口段落数",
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
                0,
                SettingType.INT,
                "审阅轮数上限（轮）",
                (),
                "笔记审阅",
                210,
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
                    visible_when=("notes.chunks_enabled", (True,))
                    if key
                    in ("chunk_seconds", "overlap_seconds", "chunk_system_prompt")
                    else ("notes.pipeline_v2_enabled", (True,))
                    if key == "assess_window_blocks"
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
                use_v2=record.meta.get("pipeline_v2"),
            )[0],
        )

    def setting(self, key):
        return self.settings.get(key)

    def _phase(self, class_id):
        return next(
            (
                p
                for p in self.ctx.scheduler.snapshot().phases
                if p.class_id == class_id and p.phase == "note"
            ),
            None,
        )

    def _update_pipeline_node(
        self,
        ctx: StepContext,
        node_id: str,
        *,
        state: str | None = None,
        completed: int | None = None,
        total: int | None = None,
        summary: str | None = None,
        visual_only: bool | None = None,
        step_skipped: bool = False,
    ) -> None:
        updater_fn = getattr(self.ctx.scheduler, "update_phase_meta", None)
        if not callable(updater_fn) or not ctx.class_id:
            return

        def mutate(meta: dict[str, Any]) -> None:
            nodes = meta.get("pipeline")
            if not isinstance(nodes, list) or not nodes:
                nodes = initial_pipeline_nodes()
                meta["pipeline"] = nodes
            if visual_only is not None:
                meta["visual_only"] = bool(visual_only)
            for node in nodes:
                if node.get("id") == node_id:
                    if state is not None:
                        node["state"] = state
                    if completed is not None:
                        node["completed"] = completed
                    if total is not None:
                        node["total"] = total
                    if summary is not None:
                        node["summary"] = summary
                    break

        updater_fn(
            ctx.class_id,
            ctx.phase,
            mutate,
            user_id=ctx.user_id,
            step_id=ctx.step_id if step_skipped else None,
            step_patch={"skipped": True} if step_skipped else None,
        )

    def _call_llm_json_or_text(
        self,
        ctx: StepContext,
        *,
        role: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
    ) -> str:
        if ctx.is_cancelled() or self._closed:
            raise RuntimeError("Note generation cancelled")
        req_id = f"notes-{role}-{uuid4().hex[:12]}"
        with self._lock:
            self._llm_requests.add(req_id)
        remove_cancel = ctx.on_cancel(lambda: self.ctx.llm.cancel(req_id))
        quota = self.ctx.service("quota")
        manual_quota = quota is not None and not getattr(
            self.ctx.llm, "_handles_quota", False
        )
        if manual_quota:
            quota.precheck_llm(user_id=ctx.user_id)
        try:
            with user_context(ctx.user_id):
                resp = self.ctx.llm.call(
                    IPCMethod.GENERATE,
                    role=role,
                    session_id=req_id,
                    class_id=ctx.class_id,
                    temperature=temperature,
                    system_prompt=system_prompt,
                    messages=[{"role": "user", "content": user_prompt}],
                )
        except QuotaExceededError:
            raise
        finally:
            remove_cancel()
            with self._lock:
                self._llm_requests.discard(req_id)
        if err := resp.get("error"):
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"{role} 调用失败: {msg}")
        if manual_quota:
            usage = resp.get("usage") or {}
            quota.charge_llm_usage(
                user_id=ctx.user_id,
                input_tokens=int(usage.get("input") or usage.get("input_tokens") or 0),
                output_tokens=int(
                    usage.get("output") or usage.get("output_tokens") or 0
                ),
                total_tokens=int(
                    usage.get("totalTokens") or usage.get("total_tokens") or 0
                ),
                reason=f"notes_{role}",
                ref_key=req_id,
            )
        return str(resp.get("content") or "")

    def _plan(
        self,
        class_id: str,
        instruction: str | None = None,
        *,
        use_v2: bool | None = None,
    ):
        with self._lock:
            if self._closed:
                raise RuntimeError("Notes service is closed")
            v2 = (
                bool(self.setting("notes.pipeline_v2_enabled"))
                if use_v2 is None
                else bool(use_v2)
            )
            prepare = next(
                (
                    p
                    for p in self.ctx.scheduler.snapshot().phases
                    if p.class_id == class_id and p.phase == "prepare"
                ),
                None,
            )
            prepare_root = PhaseWorkspace(self.ctx.data_dir, class_id, "prepare")
            if prepare is None:
                chunk_paths = {
                    name
                    for name in prepare_root.list_files()
                    if name.startswith("chunks/") and name.endswith(".md")
                }
            else:
                chunk_paths = {
                    name
                    for group in prepare.groups
                    for step in group.steps
                    for name in step.writes
                    if name == "chunks"
                    or (name.startswith("chunks/") and name.endswith(".md"))
                }

            source_group = StepGroupSpec(
                "source",
                (
                    StepSpec(
                        "source",
                        self._source,
                        title="整理原始记录",
                        reads=(
                            FileSpec(phase="prepare", path="transcript.jsonl"),
                            FileSpec(phase="prepare", path="visual.jsonl"),
                        ),
                        writes=("lecture_source.md", "source_meta.json"),
                        meta={"title": "整理原始记录"},
                    ),
                ),
            )

            if not v2:
                writer_reads = [
                    FileSpec(phase="note", path="lecture_source.md"),
                    FileSpec(phase="note", path="source_meta.json"),
                ]
                writer_reads.extend(
                    FileSpec(phase="prepare", path=name) for name in sorted(chunk_paths)
                )
                writer_reads.extend(
                    FileSpec(phase="note", path=name) for name in NOTE_HEADERS
                )

                def write_legacy(ctx):
                    self._final(ctx, instruction)

                writer_group = StepGroupSpec(
                    "write",
                    (
                        StepSpec(
                            "write",
                            write_legacy,
                            reads=tuple(writer_reads),
                            writes=tuple(NOTE_HEADERS),
                            quota_fn=lambda ctx: {"llm": 1},
                        ),
                    ),
                    depends_on=("source",),
                )
                return [source_group, writer_group], ("prepare",)

            # 7-step structured note & proactive supplementation pipeline:
            # source -> outline -> draft -> assess -> supplement -> review -> edit
            base_source_reads = (
                FileSpec(phase="note", path="lecture_source.md"),
                FileSpec(phase="note", path="source_meta.json"),
            )
            chunk_file_specs = tuple(
                FileSpec(phase="prepare", path=name) for name in sorted(chunk_paths)
            )
            note_file_specs = tuple(
                FileSpec(phase="note", path=name) for name in NOTE_HEADERS
            )

            outline_group = StepGroupSpec(
                "outline",
                (
                    StepSpec(
                        "outline",
                        lambda ctx: self._step_outline(ctx, instruction),
                        title="四分类大纲",
                        reads=(*base_source_reads, *chunk_file_specs),
                        writes=("outline.json", "outline.md"),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "四分类大纲"},
                    ),
                ),
                depends_on=("source",),
            )

            draft_group = StepGroupSpec(
                "draft",
                (
                    StepSpec(
                        "draft",
                        lambda ctx: self._step_draft(ctx, instruction),
                        title="撰写忠实初稿",
                        reads=(
                            *base_source_reads,
                            FileSpec(phase="note", path="outline.json"),
                            FileSpec(phase="note", path="outline.md"),
                            *chunk_file_specs,
                            *note_file_specs,
                        ),
                        writes=("draft_knowledge.md", *NOTE_HEADERS),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "撰写忠实初稿", "agent": True},
                    ),
                ),
                depends_on=("outline",),
            )

            assess_group = StepGroupSpec(
                "assess",
                (
                    StepSpec(
                        "assess",
                        self._step_assess,
                        title="并行补充评估",
                        reads=(
                            *base_source_reads,
                            FileSpec(phase="note", path="outline.json"),
                            FileSpec(phase="note", path="draft_knowledge.md"),
                        ),
                        writes=("assessments.json",),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "并行补充评估"},
                    ),
                ),
                depends_on=("draft",),
            )

            supplement_group = StepGroupSpec(
                "supplement",
                (
                    StepSpec(
                        "supplement",
                        self._step_supplement,
                        title="并行补充写作",
                        reads=(
                            *base_source_reads,
                            FileSpec(phase="note", path="outline.json"),
                            FileSpec(phase="note", path="draft_knowledge.md"),
                            FileSpec(phase="note", path="assessments.json"),
                            *note_file_specs,
                        ),
                        writes=("supplements.json", *NOTE_HEADERS),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "并行补充写作"},
                    ),
                ),
                depends_on=("assess",),
            )

            review_group = StepGroupSpec(
                "review",
                (
                    StepSpec(
                        "review",
                        self._step_review,
                        title="全文审阅",
                        reads=(
                            *base_source_reads,
                            FileSpec(phase="note", path="assessments.json"),
                            FileSpec(phase="note", path="supplements.json"),
                            *note_file_specs,
                        ),
                        writes=("review_report.json",),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "全文审阅"},
                    ),
                ),
                depends_on=("supplement",),
            )

            edit_group = StepGroupSpec(
                "edit",
                (
                    StepSpec(
                        "edit",
                        lambda ctx: self._step_edit(ctx, instruction),
                        title="定点修订",
                        reads=(
                            *base_source_reads,
                            FileSpec(phase="note", path="review_report.json"),
                            *note_file_specs,
                        ),
                        writes=("edit_summary.json", *NOTE_HEADERS),
                        quota_fn=lambda ctx: {"llm": 1},
                        meta={"title": "定点修订", "agent": True},
                    ),
                ),
                depends_on=("review",),
            )

            return (
                [
                    source_group,
                    outline_group,
                    draft_group,
                    assess_group,
                    supplement_group,
                    review_group,
                    edit_group,
                ],
                ("prepare",),
            )

    def _read_source_meta(self, ctx: StepContext) -> dict[str, Any]:
        meta_path = ctx.workspace.path("source_meta.json")
        if meta_path.is_file():
            try:
                return dict(json.loads(meta_path.read_text("utf-8")))
            except (OSError, ValueError):
                pass
        return {"visual_only": False, "reason": ""}

    # ------------------------------------------------- 7-Step Pipeline Runners

    def _source(self, ctx: StepContext):
        self._update_pipeline_node(ctx, "source", state="running", summary="正在合并课堂流")
        try:
            records = self._material(
                ctx,
                (
                    FileSpec(phase="prepare", path="transcript.jsonl"),
                    FileSpec(phase="prepare", path="visual.jsonl"),
                ),
            )
            if not records:
                raise RuntimeError("No lecture material is available")
            has_transcript = any(row.get("stream") == "transcript" for row in records)
            has_visual = any(row.get("stream") == "visual" for row in records)
            visual_only = not has_transcript and has_visual
            reason = ""
            if visual_only and ctx.class_id:
                status_path = PhaseWorkspace(
                    self.ctx.data_dir, ctx.class_id, "prepare", user_id=ctx.user_id
                ).resolve("stream_status.json")
                if status_path.is_file():
                    try:
                        reason = str(
                            json.loads(status_path.read_text("utf-8")).get("reason")
                            or ""
                        )
                    except (OSError, ValueError):
                        reason = ""
                if not reason:
                    reason = "no_transcript"
            ctx.workspace.path("lecture_source.md").write_text(
                render(records), encoding="utf-8"
            )
            ctx.workspace.path("source_meta.json").write_text(
                json.dumps(
                    {
                        "has_transcript": has_transcript,
                        "has_visual": has_visual,
                        "visual_only": visual_only,
                        "reason": reason,
                        "record_count": len(records),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self._update_pipeline_node(
                ctx,
                "source",
                state="completed",
                visual_only=visual_only,
                summary="仅画面模式" if visual_only else f"共 {len(records)} 条记录",
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "source", state="failed", summary=str(exc))
            raise

    def _step_outline(self, ctx: StepContext, instruction: str | None) -> None:
        self._update_pipeline_node(ctx, "outline", state="running", summary="正在划分四分类大纲")
        try:
            source_text = ctx.workspace.path("lecture_source.md").read_text("utf-8")
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            sys_prompt = adapt_prompt_for_visual_only(
                "你是严谨的大学课程讲义大纲规划专家，负责将课堂原始材料划分为 theorem / remark / proof / example 四类结构化知识段落。",
                visual_only,
            )
            extra_instr = f"\n\n用户附加生成要求：{instruction}\n" if instruction else ""
            user_prompt = f"{OUTLINE_PROMPT}{extra_instr}\n\n## 课堂来源\n\n{source_text[:48000]}"
            raw_out = self._call_llm_json_or_text(
                ctx,
                role="note_writer",
                system_prompt=sys_prompt,
                user_prompt=user_prompt,
                temperature=0.1,
            )
            outline = normalize_outline(extract_json_payload(raw_out), source_text)
            ctx.workspace.path("outline.json").write_text(
                json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            ctx.workspace.path("outline.md").write_text(
                render_outline_markdown(outline), encoding="utf-8"
            )
            self._update_pipeline_node(
                ctx,
                "outline",
                state="completed",
                summary=f"共 {len(outline['blocks'])} 个段落",
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "outline", state="failed", summary=str(exc))
            raise

    def _step_draft(self, ctx: StepContext, instruction: str | None) -> None:
        self._update_pipeline_node(ctx, "draft", state="running", summary="正在按大纲撰写忠实初稿")
        try:
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            files: dict[str, Any] = {
                "lecture_source.md": ctx.workspace.path("lecture_source.md"),
                "outline.json": ctx.workspace.path("outline.json"),
                "outline.md": ctx.workspace.path("outline.md"),
            }
            index: list[str] = []
            chunk_root = ctx.workspace.path("chunks", phase="prepare")
            if chunk_root.exists():
                for path in sorted(chunk_root.glob("*/*.md")):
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

            scope = note_scope(str(self.setting("notes.generation_mode")))
            base_sys = adapt_prompt_for_visual_only(
                f"{self.setting('notes.system_prompt')}\n\n{scope}",
                visual_only,
            )
            prompt = f"{DRAFT_PROMPT}\n\n{WRITER}"
            if instruction:
                prompt = f"{instruction}\n\n{prompt}"

            self._run_agent(
                ctx,
                FileWorkspace(files, readonly=readonly),
                "note_writer",
                base_sys,
                prompt,
                review=None,
            )
            self._validate(files)

            # Strip any premature supplement markers from faithful draft; preserve draft_knowledge.md with block tags
            raw_know = files["note_knowledge.md"].read_text("utf-8")
            faithful_with_tags = strip_premature_supplement_markers(raw_know)
            ctx.workspace.path("draft_knowledge.md").write_text(
                faithful_with_tags, encoding="utf-8"
            )
            files["note_knowledge.md"].write_text(
                strip_internal_block_comments(faithful_with_tags), encoding="utf-8"
            )
            for other in ("note_gossip.md", "note_notice.md"):
                cleaned_other = strip_internal_block_comments(
                    strip_premature_supplement_markers(files[other].read_text("utf-8"))
                )
                files[other].write_text(cleaned_other, encoding="utf-8")

            self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
            self._update_pipeline_node(ctx, "draft", state="completed", summary="初稿已就绪")
        except Exception as exc:
            self._update_pipeline_node(ctx, "draft", state="failed", summary=str(exc))
            raise

    def _step_assess(self, ctx: StepContext) -> None:
        try:
            outline = json.loads(
                ctx.workspace.path("outline.json").read_text("utf-8")
            )
            draft_raw = ctx.workspace.path("draft_knowledge.md").read_text("utf-8")
            source_text = ctx.workspace.path("lecture_source.md").read_text("utf-8")
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            supplement_level = str(self.setting("notes.supplement_level"))
            window_blocks = max(1, int(self.setting("notes.assess_window_blocks") or 4))

            _preamble, blocks, _epilogue = parse_draft_blocks(draft_raw, outline)
            windows = build_assess_windows(blocks, window_size=window_blocks, overlap=3)
            total_windows = len(windows)
            self._update_pipeline_node(
                ctx,
                "assess",
                state="running",
                completed=0,
                total=total_windows,
                summary=f"0 / {total_windows} 窗口",
            )
            ctx.report_progress(0, total_windows, "windows")

            if total_windows == 0:
                ctx.workspace.path("assessments.json").write_text("[]", encoding="utf-8")
                self._update_pipeline_node(
                    ctx, "assess", state="completed", completed=0, total=0, summary="无段落需评估"
                )
                return

            learning_svc = ServiceRegistry.get(self.ctx.services, "learning")
            sys_prompt = adapt_prompt_for_visual_only(
                f"{ASSESS_SYSTEM_PROMPT}\n\n{supplement_scope(supplement_level)}",
                visual_only,
            )

            def evaluate_window(win: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
                w_idx = int(win["window_index"])
                with user_context(ctx.user_id):
                    mastery_text = query_learning_mastery_for_blocks(
                        learning_svc, win["targets"]
                    )

                def fmt_blocks(b_list):
                    if not b_list:
                        return "（无）"
                    return "\n\n".join(
                        f"### [{b['block_id']}] ({b['kind']}) {b['title']}\n{b['text']}"
                        for b in b_list
                    )

                prompt = (
                    f"## 学生学情检索摘要（Python 预注入）\n{mastery_text}\n\n"
                    f"## READONLY_CONTEXT_BEFORE（前 3 段只读上下文，仅供防重，禁止对其产出补充项）\n"
                    f"{fmt_blocks(win['before'])}\n\n"
                    f"## TARGET BLOCKS（本次仅允许对以下 block_id 评估补充需求：{sorted(win['target_ids'])}）\n"
                    f"{fmt_blocks(win['targets'])}\n\n"
                    f"## READONLY_CONTEXT_AFTER（后 3 段只读上下文，仅供防重，禁止对其产出补充项）\n"
                    f"{fmt_blocks(win['after'])}\n\n"
                    f"## 课堂原始记录参考摘录\n{source_text[:16000]}"
                )
                raw = self._call_llm_json_or_text(
                    ctx,
                    role="supplement_assess",
                    system_prompt=sys_prompt,
                    user_prompt=prompt,
                    temperature=0.1,
                )
                items = normalize_assessment_items(
                    extract_json_payload(raw),
                    allowed_block_ids=set(win["target_ids"]),
                    supplement_level=supplement_level,
                    id_prefix=f"w{w_idx:02d}",
                )
                return w_idx, items

            results_by_win: dict[int, list[dict[str, Any]]] = {}
            done_count = 0
            progress_lock = threading.Lock()
            max_workers = min(4, max(1, total_windows))
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [pool.submit(evaluate_window, win) for win in windows]
                for fut in as_completed(futures):
                    w_idx, w_items = fut.result()
                    with progress_lock:
                        results_by_win[w_idx] = w_items
                        done_count += 1
                        cur_done = done_count
                    ctx.report_progress(cur_done, total_windows, "windows")
                    self._update_pipeline_node(
                        ctx,
                        "assess",
                        state="running",
                        completed=cur_done,
                        total=total_windows,
                        summary=f"{cur_done} / {total_windows} 窗口",
                    )

            merged_assessments: list[dict[str, Any]] = []
            for w_idx in sorted(results_by_win):
                for item in results_by_win[w_idx]:
                    merged_assessments.append(
                        {
                            **item,
                            "item_id": f"sup_{len(merged_assessments) + 1:02d}",
                        }
                    )

            ctx.workspace.path("assessments.json").write_text(
                json.dumps(merged_assessments, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._update_pipeline_node(
                ctx,
                "assess",
                state="completed",
                completed=total_windows,
                total=total_windows,
                summary=f"识别 {len(merged_assessments)} 处补充点",
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "assess", state="failed", summary=str(exc))
            raise

    def _step_supplement(self, ctx: StepContext) -> None:
        try:
            outline = json.loads(
                ctx.workspace.path("outline.json").read_text("utf-8")
            )
            draft_raw = ctx.workspace.path("draft_knowledge.md").read_text("utf-8")
            assessments = json.loads(
                ctx.workspace.path("assessments.json").read_text("utf-8")
            )
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            preamble, blocks, epilogue = parse_draft_blocks(draft_raw, outline)

            total_items = len(assessments)
            self._update_pipeline_node(
                ctx,
                "supplement",
                state="running",
                completed=0,
                total=total_items,
                summary=f"0 / {total_items} 条补充" if total_items else "无需补充，直接组装",
            )
            ctx.report_progress(0, max(1, total_items), "items")

            generated_snippets: list[dict[str, Any]] = []
            if total_items > 0:
                sys_prompt = adapt_prompt_for_visual_only(
                    SUPPLEMENT_WRITE_SYSTEM_PROMPT, visual_only
                )

                def write_one(idx: int, item: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                    before, target_blk, after = block_overlap_context(
                        blocks, str(item["block_id"]), overlap=3
                    )
                    if target_blk is None:
                        return idx, {
                            "item_id": item["item_id"],
                            "block_id": item["block_id"],
                            "empty": True,
                        }

                    def fmt_ctx(b_list):
                        if not b_list:
                            return "（无）"
                        return "\n\n".join(
                            f"### [{b['block_id']}] ({b['kind']}) {b['title']}\n{b['text']}"
                            for b in b_list
                        )

                    prompt = (
                        f"## 补充任务规格\n"
                        f"- `item_id`: {item['item_id']}\n"
                        f"- `block_id`: {item['block_id']}\n"
                        f"- `kind`: {item['kind']}\n"
                        f"- `category`: {item['category']}\n"
                        f"- `title`: {item['title']}\n"
                        f"- `anchor`: {item['anchor']}\n"
                        f"- `reason`: {item['reason']}\n"
                        f"- `instruction`: {item['instruction']}\n\n"
                        f"## 前 3 段只读上下文（防重与符号衔接）\n{fmt_ctx(before)}\n\n"
                        f"## 目标段落 [{target_blk['block_id']}] ({target_blk['kind']}) {target_blk['title']}\n"
                        f"{target_blk['text']}\n\n"
                        f"## 后 3 段只读上下文（防重与符号衔接）\n{fmt_ctx(after)}"
                    )
                    raw = self._call_llm_json_or_text(
                        ctx,
                        role="supplement_write",
                        system_prompt=sys_prompt,
                        user_prompt=prompt,
                        temperature=0.2,
                    )
                    return idx, format_supplement_snippet(item, raw)

                ordered_results: dict[int, dict[str, Any]] = {}
                done_count = 0
                progress_lock = threading.Lock()
                max_workers = min(4, max(1, total_items))
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futures = [
                        pool.submit(write_one, idx, item)
                        for idx, item in enumerate(assessments)
                    ]
                    for fut in as_completed(futures):
                        idx, snippet = fut.result()
                        with progress_lock:
                            ordered_results[idx] = snippet
                            done_count += 1
                            cur_done = done_count
                        ctx.report_progress(cur_done, total_items, "items")
                        self._update_pipeline_node(
                            ctx,
                            "supplement",
                            state="running",
                            completed=cur_done,
                            total=total_items,
                            summary=f"{cur_done} / {total_items} 条补充",
                        )
                generated_snippets = [
                    ordered_results[i] for i in sorted(ordered_results)
                ]
            else:
                ctx.report_progress(1, 1, "items")

            assembled_knowledge = assemble_supplemented_markdown(
                preamble, blocks, epilogue, generated_snippets
            )
            ctx.workspace.path("note_knowledge.md").write_text(
                assembled_knowledge, encoding="utf-8"
            )
            for other in ("note_gossip.md", "note_notice.md"):
                src_p = ctx.workspace.path(other)
                content = (
                    src_p.read_text("utf-8")
                    if src_p.is_file()
                    else NOTE_HEADERS[other]
                )
                ctx.workspace.path(other).write_text(
                    repair_marker_syntax(strip_internal_block_comments(content)),
                    encoding="utf-8",
                )
            ctx.workspace.path("supplements.json").write_text(
                json.dumps(generated_snippets, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            active_count = sum(1 for s in generated_snippets if not s.get("empty"))
            self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
            self._update_pipeline_node(
                ctx,
                "supplement",
                state="completed",
                completed=total_items,
                total=total_items,
                summary=f"已组装 {active_count} 处补充" if active_count else "初稿完整，0 处新增补充",
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "supplement", state="failed", summary=str(exc))
            raise

    def _step_review(self, ctx: StepContext) -> None:
        try:
            note_texts = {
                name: ctx.workspace.path(name).read_text("utf-8")
                for name in NOTE_HEADERS
                if ctx.workspace.path(name).is_file()
            }
            if not bool(self.setting("notes.review_enabled")):
                report = parse_review_report('{"passed": true, "summary": "已关闭自动审阅", "issues": []}', note_texts)
                report["skipped"] = True
                ctx.workspace.path("review_report.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self._update_pipeline_node(
                    ctx,
                    "review",
                    state="skipped" if report["passed"] else "completed",
                    summary="已跳过审阅" if report["passed"] else report["summary"],
                    step_skipped=bool(report["passed"]),
                )
                return

            self._update_pipeline_node(ctx, "review", state="running", summary="正在全文核对准确性与补充标记")
            source_text = ctx.workspace.path("lecture_source.md").read_text("utf-8")
            assessments_raw = ctx.workspace.path("assessments.json").read_text("utf-8")
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            scope = note_scope(str(self.setting("notes.generation_mode")))
            supplement = supplement_scope(str(self.setting("notes.supplement_level")))
            sys_prompt = adapt_prompt_for_visual_only(
                f"{V2_REVIEW_SYSTEM_PROMPT}\n\n{scope}\n\n{supplement}",
                visual_only,
            )
            notes_bundle = "\n\n".join(
                f"## 文件 `{fname}`\n\n{text}" for fname, text in note_texts.items()
            )
            user_prompt = (
                f"{REVIEW}\n\n"
                f"## 补充评估记录 (`assessments.json`)\n{assessments_raw[:8000]}\n\n"
                f"## 课堂来源 (`lecture_source.md`)\n{source_text[:32000]}\n\n"
                f"## 待审阅文稿\n\n{notes_bundle[:48000]}"
            )
            raw_review = self._call_llm_json_or_text(
                ctx,
                role="note_review",
                system_prompt=sys_prompt,
                user_prompt=user_prompt,
                temperature=0.1,
            )
            report = parse_review_report(raw_review, note_texts)
            ctx.workspace.path("review_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._update_pipeline_node(
                ctx,
                "review",
                state="completed",
                summary="审阅通过" if report["passed"] else report["summary"],
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "review", state="failed", summary=str(exc))
            raise

    def _step_edit(self, ctx: StepContext, instruction: str | None) -> None:
        try:
            report = json.loads(
                ctx.workspace.path("review_report.json").read_text("utf-8")
            )
            files: dict[str, Any] = {
                "lecture_source.md": ctx.workspace.path("lecture_source.md"),
                "review_report.json": ctx.workspace.path("review_report.json"),
            }
            readonly = tuple(files)
            for name, header in NOTE_HEADERS.items():
                files[name] = ctx.workspace.path(name)
                if not files[name].is_file():
                    files[name].write_text(header, encoding="utf-8")

            if report.get("passed", True):
                # Review passed -> skip edit step without invoking LLM!
                ctx.workspace.path("edit_summary.json").write_text(
                    json.dumps(
                        {"skipped": True, "edited": False, "summary": "审阅通过，无需定点修订"},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                self._validate(files)
                self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
                self._update_pipeline_node(
                    ctx,
                    "edit",
                    state="skipped",
                    summary="审阅通过，已跳过修订",
                    step_skipped=True,
                )
                return

            blocking_issues = [
                i
                for i in (report.get("issues") or ())
                if i.get("severity") in {"P0", "P1", "P2"}
            ] or list(report.get("issues") or ())
            self._update_pipeline_node(
                ctx,
                "edit",
                state="running",
                summary=f"正在定点修订 {len(blocking_issues)} 处审阅问题",
            )
            smeta = self._read_source_meta(ctx)
            visual_only = bool(smeta.get("visual_only"))
            scope = note_scope(str(self.setting("notes.generation_mode")))
            supplement = supplement_scope(str(self.setting("notes.supplement_level")))
            sys_prompt = adapt_prompt_for_visual_only(
                f"{self.setting('notes.system_prompt')}\n\n{scope}\n\n{supplement}",
                visual_only,
            )
            edit_prompt = EDIT_PROMPT_TEMPLATE.replace(
                "{issues_json}", json.dumps(blocking_issues, ensure_ascii=False, indent=2)
            )
            if instruction:
                edit_prompt = f"用户附加要求：{instruction}\n\n{edit_prompt}"

            self._run_agent(
                ctx,
                FileWorkspace(files, readonly=readonly),
                "note_writer",
                sys_prompt,
                edit_prompt,
                review=None,
            )
            for name in NOTE_HEADERS:
                files[name].write_text(
                    repair_marker_syntax(
                        strip_internal_block_comments(files[name].read_text("utf-8"))
                    ),
                    encoding="utf-8",
                )
            self._validate(files)
            summary_msg = f"已完成单轮定点修订（修复 {len(blocking_issues)} 项问题）"
            ctx.workspace.path("edit_summary.json").write_text(
                json.dumps(
                    {
                        "skipped": False,
                        "edited": True,
                        "fixed_count": len(blocking_issues),
                        "summary": summary_msg,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
            self._update_pipeline_node(
                ctx,
                "edit",
                state="completed",
                summary=summary_msg,
            )
        except Exception as exc:
            self._update_pipeline_node(ctx, "edit", state="failed", summary=str(exc))
            raise

    # ---------------------------------------------- Chunk & Live Notes Helpers

    def chunk_group(self, index, start, end, context_start, reads, dependencies):
        step_id = f"chunk_note_{index:04d}"

        def run(ctx):
            duration = end - start if end is not None else None
            ctx.report_progress(0, duration, "seconds")
            self._chunk(ctx, index, start, end, context_start, reads)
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
        uid = str(event.get("user_id") or get_current_user_id())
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
        uid = str(meta.get("user_id") or get_current_user_id())
        streams = tuple(
            name
            for name, service in (("stt", stt), ("vlm", vlm))
            if service is not None
        )
        with self._live_condition:
            self._live_progress[(uid, class_id)] = {name: [0.0, False] for name in streams}

        def run(ctx):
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
            received = max(
                (value[0] for value in self._live_progress[(ctx.user_id, ctx.class_id)].values()),
                default=0.0,
            )
            ctx.report_progress(0, received, "seconds")

        def wake():
            with self._live_condition:
                self._live_condition.notify_all()

        remove_cancel = ctx.on_cancel(wake)
        try:
            while not ctx.is_cancelled():
                with self._live_condition:
                    progress = self._live_progress[(ctx.user_id, ctx.class_id)]

                    def ready(progress=progress, index=index):
                        return (
                            ctx.is_cancelled()
                            or self._closed
                            or not progress
                            or all(value[1] for value in progress.values())
                            or min(
                                value[0] if not value[1] else float("inf")
                                for value in progress.values()
                            )
                            >= (index + 1) * seconds
                        )

                    self._live_condition.wait_for(ready)
                    if ctx.is_cancelled() or self._closed:
                        return
                    final = all(value[1] for value in progress.values())
                    end = (
                        max((value[0] for value in progress.values()), default=0.0)
                        if final
                        else (index + 1) * seconds
                    )
                start = index * seconds
                if end <= start:
                    return
                finish = min((index + 1) * seconds, end)
                names = tuple(f"chunks/{index:04d}/{name}" for name in NOTE_HEADERS)
                if not all(published.resolve(name).is_file() for name in names):
                    records = collect_material(self.ctx, ctx.class_id)
                    self._chunk(
                        ctx,
                        index,
                        start,
                        finish,
                        max(0, start - overlap),
                        (),
                        records=records,
                    )
                    if ctx.is_cancelled():
                        return
                    ctx.workspace.commit((*names, f"chunks/{index:04d}/interval.json"))
                    self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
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
                if row.get("error") and not row.get("text"):
                    error = row["error"]
                    row = {
                        **row,
                        "text": error.get("message", str(error))
                        if isinstance(error, dict)
                        else str(error),
                    }
                if str(row.get("text", "")).strip():
                    records.append({**row, "stream": stream, "origin": ctx.class_id})
        records.sort(key=lambda row: (float(row.get("start") or 0), row["stream"]))
        return records

    def generate(self, class_id, instruction=None):
        with self._lock:
            v2 = bool(self.setting("notes.pipeline_v2_enabled"))
            groups, depends_on = self._plan(class_id, instruction, use_v2=v2)
            phase_meta: dict[str, Any] = {
                "title": "完整笔记",
                "instruction": instruction,
                "pipeline_v2": v2,
            }
            if v2:
                phase_meta["pipeline"] = initial_pipeline_nodes()
            record = self.ctx.scheduler.create_phase(
                class_id,
                "note",
                groups,
                depends_on=depends_on,
                replace_completed=True,
                meta=phase_meta,
            )
        return {"ok": True, "phase": record.model_dump()}

    def _run_agent(
        self,
        ctx: StepContext,
        workspace: FileWorkspace,
        role: str,
        system: str,
        prompt: str,
        review=None,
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
                },
            }
            session = self.agent.create_session(**arguments)
            self._active[session.id] = (ctx.user_id, str(ctx.class_id))
        remove_cancel = ctx.on_cancel(lambda: self.agent.cancel(session.id))

        def on_event(event):
            if ctx.is_cancelled():
                self.agent.cancel(session.id)
            if event.type == AgentEventType.FILE:
                self.ctx.events.emit("reader.updated", class_id=ctx.class_id)

        try:
            result = self.agent.run(session.id, prompt, on_event=on_event)
            if result.error:
                raise RuntimeError(result.error)
            if review and not result.review_passed:
                raise RuntimeError("The saved notes do not have a passing review")
            return result
        finally:
            remove_cancel()
            self.agent.close(session.id)
            with self._lock:
                self._active.pop(session.id, None)

    def _chunk(self, ctx, index, start, end, context_start, reads, *, records=None):
        if records is None:
            records = self._material(ctx, reads)
        if end is None:
            end = max(
                (float(row.get("end") or row.get("start") or 0) for row in records),
                default=0,
            )
        core, context = [], []
        for row in records:
            lo = float(row.get("start") or 0)
            hi = float(row.get("end") or lo)
            if start <= lo < end:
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
        for name, header in NOTE_HEADERS.items():
            files[name] = ctx.workspace.path(f"chunks/{index:04d}/{name}")
            files[name].parent.mkdir(parents=True, exist_ok=True)
            files[name].write_text(header, encoding="utf-8")
        ctx.workspace.path(f"chunks/{index:04d}/interval.json").write_text(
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
        """Legacy 2-step fallback writer when `notes.pipeline_v2_enabled` is False."""
        files = {"lecture_source.md": ctx.workspace.path("lecture_source.md")}
        index = []
        chunk_root = ctx.workspace.path("chunks", phase="prepare")
        if chunk_root.exists():
            for path in sorted(chunk_root.glob("*/*.md")):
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
        visual_only = bool(self._read_source_meta(ctx).get("visual_only"))
        scope = note_scope(str(self.setting("notes.generation_mode")))
        supplement = supplement_scope(str(self.setting("notes.supplement_level")))
        requirements = f"{scope}\n\n{supplement}"
        writer_system = adapt_prompt_for_visual_only(
            f"{self.setting('notes.system_prompt')}\n\n{requirements}", visual_only
        )
        reviewer_system = adapt_prompt_for_visual_only(
            f"{self.setting('notes.reviewer_prompt')}\n\n{requirements}", visual_only
        )
        review = None
        if self.setting("notes.review_enabled"):
            review = {
                "prompt": REVIEW,
                "role": "note_review",
                "system": reviewer_system,
                "maxRounds": int(self.setting("notes.review_max_rounds")),
                "targets": list(NOTE_HEADERS),
                "sources": ["lecture_source.md"],
            }
        prompt = instruction or WRITER
        if review:
            prompt += (
                "\n保存文稿后调用 request_review．每次修改后再次调用，直到审阅通过．"
            )
        self._run_agent(
            ctx,
            FileWorkspace(files, readonly=readonly),
            "note_writer",
            writer_system,
            prompt,
            review,
        )
        self._validate(files)
        self.ctx.events.emit("reader.updated", class_id=ctx.class_id)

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
        phase = self._phase(class_id) if class_id else None
        return {
            "generation_state": GenerationState.GENERATING
            if phase and phase.state != TaskState.COMPLETED
            else GenerationState.FINISHED
            if phase
            else GenerationState.NOT_STARTED,
            "phase": phase.model_dump() if phase else None,
        }

    def stop(self, class_id):
        uid = require_user_id()
        with self._lock:
            sessions = [
                sid
                for sid, owner in self._active.items()
                if owner == (uid, str(class_id))
            ]
        for session in sessions:
            self.agent.cancel(session)
        self.ctx.scheduler.cancel_phase(class_id, "note", user_id=uid)
        return {"ok": True}

    def source_path(self, class_id):
        path = PhaseWorkspace(self.ctx.data_dir, class_id, "note").resolve(
            "lecture_source.md"
        )
        return path if path.is_file() else None

    @staticmethod
    def note_files(kind=NotePublication.FINAL):
        prefix = "chunk_note" if kind == NotePublication.CHUNK else "note"
        return {key: (f"{prefix}_{key}.md", label) for key, label in LABELS.items()}

    def teardown(self):
        with self._lock:
            self._closed = True
            sessions = tuple(self._active)
            llm_reqs = tuple(self._llm_requests)
        with self._live_condition:
            self._live_condition.notify_all()
        for session in sessions:
            self.agent.cancel(session)
        for req in llm_reqs:
            self.ctx.llm.cancel(req)
