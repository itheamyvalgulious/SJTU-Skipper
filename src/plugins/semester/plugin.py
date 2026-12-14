"""Course-level Semester Review plugin (`Scope(kind="course", id=course_id)`, phase `semester`).

Features:
- Course material upload/list/delete (`.md`, `.txt`, `.pdf` via deterministic `pypdf` extraction)
  stored under `users/<uid>/courses/<course_id>/materials/` (outside `phases/`).
- Missing-source class detection: automatically schedules `(uid, class:<cid>, "prepare")` with
  `auto_note=False` and attaches cross-scope `await` dependencies.
- `collect`: parallel per-class & per-material knowledge-point extraction with SHA-256 content-hash
  incremental cache (`kp_cache.json`), prioritizing full notes > chunk notes > raw logs.
- `write`: knowledge-system organization (`note_semester_review.md`) with `recall` extension tool
  that dispatches a fixed-system-prompt subagent (`semester_recall`) over expanded raw windows,
  plus whole-document review also able to invoke `recall`.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.agent_types import AgentEventType, AgentToolName, IPCMethod
from core.class_material import read_log, render
from core.context import (
    require_user_id,
    user_classes_dir,
    user_context,
    user_courses_dir,
)
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    FileSpec,
    PhaseDep,
    PhaseKey,
    PhaseWorkspace,
    Scope,
    StepContext,
    StepGroupSpec,
    StepSpec,
    TaskState,
)
from core.workspace import FileWorkspace

ALLOWED_MATERIAL_EXTENSIONS = frozenset({".md", ".txt", ".pdf"})

RECALL_SUBAGENT_SYSTEM_PROMPT = """你是学期复习管线的专用原始记录回看子代理（固定职责 `semester_recall`）．
主写作或审阅代理在整合跨课次知识体系时对某处细节存疑，向你提供了指定课次或课程资料的展开原始记录窗口及查询问题．
请严格依据提供的原始记录（语音转写、板书画面识别或课程资料原文）如实核查并总结回答：
1. 精确摘录并还原原始定义、定理前提、公式推导步骤、例题数值或考核要求，保留时间段或章节定位；
2. 原始记录中未出现的内容必须明确回答“原始记录未提及”，严禁臆造；
3. 输出简洁、高信息密度的核查结论，供主代理直接引用成稿．"""

EXTRACT_SYSTEM_PROMPT = """你是大学课程知识点提取助手（角色 `semester_extract`）．
笔记中的 {+…+} 和 ::: fill 表示课堂内容补充，::: extra 表示课外补充．摘录时在 summary 中注明对应部分的归属，不得把补充或无来源的摘录当作教师讲述．
请从给定的单次课笔记或课堂原始记录中，提取结构化核心知识点清单，并仅输出 JSON：
```json
{
  "points": [
    {
      "topic": "核心概念/定理/方法名称",
      "category": "definition | theorem | proof_idea | example | notice",
      "summary": "包含完整前提条件、核心公式与关键结论的凝练摘要",
      "citation": "来源时间段或章节标题"
    }
  ]
}
```"""

SEMESTER_WRITER_SYSTEM_PROMPT = """你负责把一门课程整个学期的多课次知识索引与补充资料整合为一份**知识体系式**学期复习总纲 `note_semester_review.md`．

### 组织与写作准则
1. **按学科知识体系重构章节**（如基础定义与公理 → 核心定理体系与等价刻画 → 典型证明方法与技巧 → 综合例题与易错反例 → 考试重点与课程要求），严禁按“第 1 节课、第 2 节课”拼成流水账！
2. 完整读取 `knowledge_index.md`（及 `knowledge_index.json`）中的全部课次与资料知识点，合并跨课次重复定义，统一全学期符号体系，梳理定理之间的逻辑依赖关系．合并时保留课堂内容补充与课外补充的归属，不得仅凭摘要断言教师讲过某项内容．
3. **主动使用 `recall` 工具回看原始记录**：当某条知识点摘要的前提条件不完整、关键证明步骤存疑、或需要核实原始例题/板书细节时，调用 `recall(source_id=..., query=..., start_sec=..., end_sec=...)` 派出回看子代理核查原始课堂记录或课程资料！
4. 行内公式只用 `$...$`，行间公式只用独立成行的 `$$`（内部不留空行）．在每个核心专题末尾标注来源课次/资料引用（如 `（来源：课次 <id> / 资料 <文件名>）`）．
5. 将完整复习总纲写入并保存到 `note_semester_review.md`．"""

SEMESTER_REVIEW_SYSTEM_PROMPT = """你是学期复习总纲独立审阅者（角色 `semester_review`），只读核对 `knowledge_index.md` 与 `note_semester_review.md`．
必要时你也可调用 `recall` 工具核查任意课次或资料的原始记录．
检查复习总纲是否按知识体系组织（而非逐课流水账）、核心定理前提与公式是否准确、跨课次核心主题是否有遗漏．核对补充内容的归属，指出误作课堂事实的内容．
最终只输出 JSON：
{"correct": true, "explanation": "1-2句总体依据", "confidence": 0.9, "findings": []}"""


def _safe_filename(name: str) -> str:
    base = Path(name or "material.txt").name.strip()
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base)
    return cleaned or "material.txt"


def extract_material_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_MATERIAL_EXTENSIONS:
        raise ValueError(f"不支持的资料格式 {ext!r}，仅支持 .md、.txt、.pdf")
    if ext in {".md", ".txt"}:
        return data.decode("utf-8", errors="replace").strip()
    pages: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data))
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"### Page {idx}\n\n{txt}")
    except PyPdfError as exc:
        raise ValueError("无法读取 PDF．请检查文件是否损坏或加密．") from exc
    return "\n\n".join(pages).strip()


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _note_body(path: Path) -> str:
    if not path.is_file(follow_symlinks=False):
        return ""
    text = path.read_text("utf-8").strip()
    return (
        text
        if any(
            line.strip() and not line.lstrip().startswith("#")
            for line in text.splitlines()
        )
        else ""
    )


class SemesterService:
    def __init__(self, plugin: SemesterPlugin) -> None:
        self._plugin = plugin

    def list_materials(self, course_id: str) -> dict[str, Any]:
        return self._plugin.list_materials(course_id)

    def upload_material(
        self, course_id: str, filename: str, content: bytes
    ) -> dict[str, Any]:
        return self._plugin.upload_material(course_id, filename, content)

    def delete_material(self, course_id: str, material_id: str) -> dict[str, Any]:
        return self._plugin.delete_material(course_id, material_id)

    def generate(
        self,
        course_id: str,
        *,
        instruction: str | None = None,
        class_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        return self._plugin.generate(
            course_id, instruction=instruction, class_ids=class_ids
        )

    def status(self, course_id: str) -> dict[str, Any]:
        return self._plugin.status(course_id)

    def stop(self, course_id: str) -> dict[str, Any]:
        return self._plugin.stop(course_id)


def extract_json_payload(raw_text: str) -> Any:
    """Extract a JSON object or array from raw LLM output (handling markdown code fences)."""
    text = (raw_text or "").strip()
    if not text:
        return None
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    candidates = [*fenced, text]
    for cand in candidates:
        cleaned = cand.strip()
        if not cleaned:
            continue
        with suppress(ValueError):
            return json.loads(cleaned)
        # Try finding outermost {...} or [...]
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            lo = cleaned.find(open_ch)
            hi = cleaned.rfind(close_ch)
            if lo != -1 and hi > lo:
                try:
                    return json.loads(cleaned[lo : hi + 1])
                except ValueError:
                    continue
    return None


class SemesterPlugin(Plugin):
    id = "semester"
    permissions = (
        PermissionSpec("semester.review.generate", "生成学期复习", Decision.ALLOW),
        PermissionSpec("semester.review.read", "查看学期复习", Decision.ALLOW),
        PermissionSpec("semester.material.read", "查看复习资料", Decision.ALLOW),
        PermissionSpec("semester.material.upload", "上传复习资料", Decision.ALLOW),
        PermissionSpec("semester.material.delete", "删除复习资料", Decision.ALLOW),
    )
    requires = ("settings", "agent")
    optional_requires = ("input", "prepare", "notes", "reader", "learning")
    provides = ("semester",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.agent = ctx.require("agent")
        self._lock = threading.RLock()
        self._active_sessions: dict[str, StepContext] = {}
        self._closed = False

        for role, title in (
            ("semester_extract", "学期知识点提取"),
            ("semester_writer", "学期复习写作"),
            ("semester_recall", "学期原始记录回看"),
            ("semester_review", "学期复习审阅"),
        ):
            ctx.llm.register_role(self.id, role, title)

        self.agent.register_extension(
            self.id,
            AgentExtension(
                id="semester_recall",
                roles=("semester_writer", "semester_review"),
                tools=(
                    AgentExtensionTool(
                        name="recall",
                        description=(
                            "派出专用回看子代理（semester_recall）查阅指定课次（class:<id>）或课程资料（material:<id>）"
                            "的展开原始记录窗口，返回针对 query 的精确核查结论。"
                        ),
                        parameters={
                            "type": "object",
                            "properties": {
                                "source_id": {
                                    "type": "string",
                                    "description": "来源标识，如 class:lec1 或 material:mat_01 或直接课次 ID",
                                },
                                "query": {
                                    "type": "string",
                                    "description": "需要回看核实的具体定理条件、证明步骤、公式或通知细节问题",
                                },
                                "start_sec": {
                                    "type": "number",
                                    "description": "可选起始秒数（针对课次原始转写/画面时间窗口，默认自动展开前后上下文）",
                                },
                                "end_sec": {
                                    "type": "number",
                                    "description": "可选结束秒数",
                                },
                            },
                            "required": ["source_id", "query"],
                        },
                        handler=self._handle_recall_tool,
                        label="回看原始记录",
                    ),
                ),
            ),
        )

        ctx.scheduler.register_phase_factory(
            "semester",
            lambda record: self._build_groups(
                record.scope.id,
                list(record.meta.get("class_ids") or ()),
                record.meta.get("instruction"),
                user_id=record.user_id,
            ),
        )
        ctx.register_service("semester", SemesterService(self))

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            sessions = tuple(self._active_sessions.items())
        for sid, ctx in sessions:
            with user_context(ctx.user_id):
                self.agent.cancel(sid)
        self.agent.unregister_extensions(self.id)

    # ------------------------------------------------- Course Materials Storage

    def _materials_dir(self, uid: str, course_id: str) -> Path:
        Scope(kind="course", id=course_id)
        directory = user_courses_dir(self.ctx.data_dir, uid) / course_id / "materials"
        if directory.resolve() != self.ctx.data_dir.resolve() / directory.relative_to(
            self.ctx.data_dir
        ):
            raise ValueError("Invalid course directory")
        return directory

    def _manifest_path(self, uid: str, course_id: str) -> Path:
        return self._materials_dir(uid, course_id) / "manifest.json"

    def _read_manifest(self, uid: str, course_id: str) -> list[dict[str, Any]]:
        mpath = self._manifest_path(uid, course_id)
        if mpath.is_symlink():
            raise ValueError("Invalid material manifest path")
        try:
            data = json.loads(mpath.read_text("utf-8"))
        except FileNotFoundError:
            return []
        if not isinstance(data, list):
            raise TypeError("Invalid material manifest")
        for item in data:
            if not isinstance(item, dict) or not all(
                isinstance(item.get(key), str) and item[key]
                for key in ("id", "name", "raw_file", "extracted_file")
            ):
                raise ValueError("Invalid material entry")
            for key in ("raw_file", "extracted_file"):
                path = mpath.parent / item[key]
                if (
                    path.name != item[key]
                    or path.name == ".."
                    or path.is_symlink()
                    or path == mpath
                ):
                    raise ValueError("Invalid material path")
        return data

    def _write_manifest(
        self, uid: str, course_id: str, items: list[dict[str, Any]]
    ) -> None:
        _save_json(self._manifest_path(uid, course_id), items)

    def _register_course_scope(self, uid: str, course_id: str) -> None:
        db = self.ctx.service("central_db")
        if db is not None and not db.owns_scope(uid, "course", course_id):
            db.register_scope(uid, "course", course_id)

    def list_materials(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        return {
            "course_id": course_id,
            "materials": self._read_manifest(uid, course_id),
        }

    def upload_material(
        self, course_id: str, filename: str, content: bytes
    ) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        if not content:
            raise ValueError("上传资料内容不能为空")
        safe_name = _safe_filename(filename)
        extracted = extract_material_text(safe_name, content)
        if not extracted:
            raise ValueError("未能从上传文件中提取到有效文本内容")

        self._register_course_scope(uid, course_id)
        sha256 = hashlib.sha256(extracted.encode("utf-8")).hexdigest()
        mat_id = f"mat_{uuid4().hex[:10]}"
        mdir = self._materials_dir(uid, course_id)
        mdir.mkdir(parents=True, exist_ok=True)

        raw_rel = f"{mat_id}_{safe_name}"
        ext_rel = f"{mat_id}.extracted.md"

        entry = {
            "id": mat_id,
            "name": safe_name,
            "filename": safe_name,
            "size_bytes": len(content),
            "char_count": len(extracted),
            "sha256": sha256,
            "raw_file": raw_rel,
            "extracted_file": ext_rel,
            "created_at": time.time(),
        }
        with self._lock:
            manifest = self._read_manifest(uid, course_id)
            manifest.append(entry)
            try:
                (mdir / raw_rel).write_bytes(content)
                (mdir / ext_rel).write_text(extracted, encoding="utf-8")
                self._write_manifest(uid, course_id, manifest)
            except Exception:
                (mdir / raw_rel).unlink(missing_ok=True)
                (mdir / ext_rel).unlink(missing_ok=True)
                raise
        return {
            "ok": True,
            "material": entry,
            "materials": manifest if self.ctx.can("semester.material.read") else [],
        }

    def delete_material(self, course_id: str, material_id: str) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        mdir = self._materials_dir(uid, course_id)
        with self._lock:
            manifest = self._read_manifest(uid, course_id)
            target = next(
                (
                    x
                    for x in manifest
                    if x["id"] == material_id or x.get("filename") == material_id
                ),
                None,
            )
            if target is None:
                raise KeyError(f"Material not found: {material_id}")
            manifest = [x for x in manifest if x is not target]
            self._write_manifest(uid, course_id, manifest)
            for key in ("raw_file", "extracted_file"):
                (mdir / target[key]).unlink(missing_ok=True)
        return {
            "ok": True,
            "materials": manifest if self.ctx.can("semester.material.read") else [],
        }

    # ------------------------------- Course Class Discovery & Auto-Prepare Plan

    def _discover_course_classes(
        self, uid: str, course_id: str, explicit_ids: list[str] | None
    ) -> list[dict[str, Any]]:
        classes_by_id: dict[str, dict[str, Any]] = {}
        cdir = user_classes_dir(self.ctx.data_dir, uid)
        if cdir.is_dir():
            for meta_file in sorted(cdir.glob("*/meta.json")):
                try:
                    m = json.loads(meta_file.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(m, dict):
                    continue
                cid = meta_file.parent.name
                if m.get("class_id") and str(m["class_id"]) != cid:
                    continue
                m["class_id"] = cid
                if explicit_ids is not None:
                    if cid in explicit_ids:
                        classes_by_id[cid] = m
                elif str(m.get("course_id") or "") == str(course_id):
                    classes_by_id[cid] = m

        input_svc = self.ctx.service("input")
        if input_svc is not None:
            with user_context(uid), suppress(Exception):
                all_cls = input_svc.get_classes()
                if isinstance(all_cls, list):
                    for item in all_cls:
                        if not isinstance(item, dict):
                            continue
                        cid = str(item.get("class_id") or item.get("id") or "")
                        if not cid:
                            continue
                        if explicit_ids is not None:
                            if cid in explicit_ids:
                                classes_by_id.setdefault(cid, item)
                        elif str(item.get("course_id") or "") == str(course_id):
                            classes_by_id.setdefault(cid, item)

        if explicit_ids is not None:
            for cid in explicit_ids:
                classes_by_id.setdefault(cid, {"class_id": cid, "course_id": course_id})
        return [classes_by_id[k] for k in sorted(classes_by_id)]

    @staticmethod
    def _class_has_usable_material(user_cls_root: Path) -> bool:
        note_md = user_cls_root / "phases" / "note" / "note_knowledge.md"
        if _note_body(note_md):
            return True
        prep = user_cls_root / "phases" / "prepare"
        if any(_note_body(p) for p in prep.glob("chunks/*/note_knowledge.md")):
            return True
        for raw_name in ("transcript.jsonl", "visual.jsonl"):
            rp = prep / raw_name
            if any(str(row.get("text") or "").strip() for row in read_log(rp)):
                return True
        return False

    def generate(
        self,
        course_id: str,
        *,
        instruction: str | None = None,
        class_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        uid = require_user_id()
        if self._closed:
            raise RuntimeError("The semester service is closed")
        course_scope = Scope(kind="course", id=course_id)
        self._register_course_scope(uid, course_id)

        discovered = self._discover_course_classes(uid, course_id, class_ids)
        cids = []
        for item in discovered:
            cid = Scope(id=str(item.get("class_id") or item.get("id") or "")).id
            if str(item.get("course_id") or course_id) != course_id:
                raise ValueError("The class does not belong to this course")
            cids.append(cid)
        materials = self._read_manifest(uid, course_id)
        if not cids and not materials:
            raise ValueError(
                "该课程下暂无已关联课次或上传资料，请先加载课程课次或上传复习资料。"
            )

        snap = self.ctx.scheduler.user_snapshot(uid)
        active_by_key = {(p.scope.kind, p.scope.id, p.phase): p for p in snap.phases}
        existing_review = active_by_key.get(("course", course_id, "semester"))
        if existing_review and existing_review.state != TaskState.COMPLETED:
            raise RuntimeError("A semester review is already active")
        prepare = self.ctx.service("prepare")
        auto_prepared: list[str] = []
        await_deps: list[PhaseDep] = []

        missing = set()
        if prepare is not None:
            classes = user_classes_dir(self.ctx.data_dir, uid)
            for cid in cids:
                if any(
                    (phase := active_by_key.get(("class", cid, name))) is not None
                    and phase.state != TaskState.COMPLETED
                    for name in ("prepare", "note")
                ):
                    continue
                if not self._class_has_usable_material(classes / cid):
                    missing.add(cid)
            if missing:
                self.ctx.require_permission("prepare.run")

        for cid in cids:
            prep_rec = active_by_key.get(("class", cid, "prepare"))
            note_rec = active_by_key.get(("class", cid, "note"))

            if cid in missing:
                try:
                    with user_context(uid):
                        prepare.start_class(cid, auto_note=False)
                    auto_prepared.append(cid)
                    await_deps.append(
                        PhaseDep(
                            key=PhaseKey(
                                user_id=uid,
                                scope=Scope(kind="class", id=cid),
                                phase="prepare",
                            ),
                            mode="await",
                        )
                    )
                    continue
                except Exception:
                    self.ctx.logger.exception("Auto-prepare skipped for %s", cid)

            # Attach await dependencies on any unfinished prepare/note phase of this course's classes
            if prep_rec is not None and prep_rec.state != TaskState.COMPLETED:
                await_deps.append(
                    PhaseDep(
                        key=PhaseKey(
                            user_id=uid,
                            scope=Scope(kind="class", id=cid),
                            phase="prepare",
                        ),
                        mode="await",
                    )
                )
            if note_rec is not None and note_rec.state != TaskState.COMPLETED:
                await_deps.append(
                    PhaseDep(
                        key=PhaseKey(
                            user_id=uid,
                            scope=Scope(kind="class", id=cid),
                            phase="note",
                        ),
                        mode="await",
                    )
                )

        groups = self._build_groups(course_id, cids, instruction, user_id=uid)
        record = self.ctx.scheduler.create_phase(
            course_scope,
            "semester",
            groups,
            user_id=uid,
            depends_on=await_deps,
            replace_completed=True,
            meta={
                "title": f"学期复习（{course_id}）",
                "course_id": course_id,
                "class_ids": cids,
                "auto_prepared_classes": auto_prepared,
                "instruction": instruction,
            },
        )
        return {
            "ok": True,
            "course_id": course_id,
            "auto_prepared_classes": auto_prepared,
            "phase": record.model_dump(),
        }

    def _build_groups(
        self,
        course_id: str,
        class_ids: list[str],
        instruction: str | None,
        *,
        user_id: str | None = None,
    ) -> list[StepGroupSpec]:
        cross_reads: list[FileSpec] = []
        for cid in class_ids:
            c_scope = Scope(kind="class", id=cid)
            cross_reads.extend(
                (
                    FileSpec(scope=c_scope, phase="note", path="note_knowledge.md"),
                    FileSpec(scope=c_scope, phase="prepare", path="chunks"),
                    FileSpec(scope=c_scope, phase="prepare", path="transcript.jsonl"),
                    FileSpec(scope=c_scope, phase="prepare", path="visual.jsonl"),
                )
            )

        def collect_quota(ctx):
            limit = next(
                (
                    pool["limit"]
                    for pool in self.ctx.scheduler.list_pools()
                    if pool["id"] == "llm"
                ),
                1,
            )
            count = len(class_ids) + len(self._read_manifest(ctx.user_id, course_id))
            return {"llm": min(4, limit, max(1, count))}

        collect_group = StepGroupSpec(
            "collect",
            (
                StepSpec(
                    "collect",
                    lambda ctx: self._run_collect(ctx, course_id, class_ids),
                    title="并行提取知识点",
                    reads=tuple(cross_reads),
                    writes=("knowledge_index.json", "knowledge_index.md"),
                    quota_fn=collect_quota,
                    meta={"title": "并行提取知识点"},
                ),
            ),
        )
        write_group = StepGroupSpec(
            "write",
            (
                StepSpec(
                    "write",
                    lambda ctx: self._run_write(ctx, course_id, instruction),
                    title="知识体系成稿与审阅",
                    reads=(
                        FileSpec(phase="semester", path="knowledge_index.json"),
                        FileSpec(phase="semester", path="knowledge_index.md"),
                        *cross_reads,
                    ),
                    writes=("note_semester_review.md",),
                    quota_fn=lambda ctx: {"llm": 1},
                    meta={"title": "知识体系成稿与审阅", "agent": True},
                ),
            ),
            depends_on=("collect",),
        )
        return [collect_group, write_group]

    # --------------------------------------- Step 1: Parallel Cached `collect`

    def _call_llm(
        self,
        ctx: StepContext,
        *,
        role: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
    ) -> str:
        uid = ctx.user_id
        req_id = f"sem-{role}-{uuid4().hex[:12]}"
        quota = self.ctx.service("quota")
        manual_quota = quota is not None and not getattr(
            self.ctx.llm, "_handles_quota", False
        )
        if manual_quota:
            quota.precheck_llm(user_id=uid)

        def cancel():
            with user_context(uid):
                self.ctx.llm.cancel(req_id)

        remove_cancel = ctx.on_cancel(cancel)
        try:
            with user_context(uid):
                if self._closed or ctx.is_cancelled():
                    raise RuntimeError("Semester review cancelled")
                resp = self.ctx.llm.call(
                    IPCMethod.GENERATE,
                    role=role,
                    session_id=req_id,
                    temperature=temperature,
                    system_prompt=system_prompt,
                    messages=[{"role": "user", "content": user_prompt}],
                )
        finally:
            remove_cancel()
        if err := resp.get("error"):
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"{role} 调用失败: {msg}")
        if manual_quota:
            usage = resp.get("usage") or {}
            quota.charge_llm_usage(
                user_id=uid,
                input_tokens=int(usage.get("input") or usage.get("input_tokens") or 0),
                output_tokens=int(
                    usage.get("output") or usage.get("output_tokens") or 0
                ),
                total_tokens=int(
                    usage.get("totalTokens") or usage.get("total_tokens") or 0
                ),
                reason=f"semester_{role}",
                ref_key=req_id,
            )
        content = str(resp.get("content") or "").strip()
        if not content or resp.get("finish_reason", "stop") != "stop":
            raise RuntimeError(f"Incomplete response from {role}")
        return content

    def _cache_path(self, uid: str, course_id: str) -> Path:
        return user_courses_dir(self.ctx.data_dir, uid) / course_id / "kp_cache.json"

    @staticmethod
    def _parse_points(raw_text: str, default_source: str) -> list[dict[str, Any]]:

        payload = extract_json_payload(raw_text)
        raw_pts: list[Any] = []
        if isinstance(payload, dict) and isinstance(payload.get("points"), list):
            raw_pts = payload["points"]
        elif isinstance(payload, list):
            raw_pts = payload
        points: list[dict[str, Any]] = []
        for item in raw_pts:
            if not isinstance(item, dict):
                continue
            topic = str(item.get("topic") or "").strip()
            summary = str(item.get("summary") or "").strip()
            if topic or summary:
                points.append(
                    {
                        "topic": topic or default_source,
                        "category": str(item.get("category") or "theorem"),
                        "summary": summary or topic,
                        "citation": str(item.get("citation") or default_source),
                    }
                )
        if not points and raw_text.strip():
            points.append(
                {
                    "topic": default_source,
                    "category": "theorem",
                    "summary": raw_text.strip()[:500],
                    "citation": default_source,
                }
            )
        return points

    def _resolve_class_best_source(
        self, ctx: StepContext, cid: str
    ) -> tuple[str, str] | None:
        """Follow strict priority: full note > chunk notes > raw transcript/visual logs."""
        c_scope = Scope(kind="class", id=cid)
        full_note = ctx.workspace.path("note_knowledge.md", phase="note", scope=c_scope)
        if txt := _note_body(full_note):
            return "full_note", txt

        chunk_dir = ctx.workspace.path("chunks", phase="prepare", scope=c_scope)
        if chunk_dir.is_dir():
            chunk_texts = [
                _note_body(p) for p in sorted(chunk_dir.glob("*/note_knowledge.md"))
            ]
            combined_chunks = "\n\n".join(t for t in chunk_texts if t)
            if combined_chunks:
                return "chunk_notes", combined_chunks

        records: list[dict[str, Any]] = []
        for stream, fname in (
            ("transcript", "transcript.jsonl"),
            ("visual", "visual.jsonl"),
        ):
            fpath = ctx.workspace.path(fname, phase="prepare", scope=c_scope)
            for row in read_log(fpath):
                if str(row.get("text") or "").strip():
                    records.append({**row, "stream": stream, "origin": cid})
        if records:
            records.sort(key=lambda r: (float(r.get("start") or 0), r["stream"]))
            return "raw_logs", render(records)
        return None

    def _run_collect(
        self, ctx: StepContext, course_id: str, class_ids: list[str]
    ) -> None:
        uid = ctx.user_id
        cache_file = self._cache_path(uid, course_id)
        cache: dict[str, dict[str, Any]] = {}
        if cache_file.is_file(follow_symlinks=False):
            try:
                stored = json.loads(cache_file.read_text("utf-8"))
                if isinstance(stored, dict):
                    cache = stored
            except (OSError, ValueError):
                cache = {}

        sources_to_extract: list[dict[str, Any]] = []
        skipped_classes: list[str] = []

        for cid in class_ids:
            resolved = self._resolve_class_best_source(ctx, cid)
            if resolved is None:
                skipped_classes.append(cid)
                continue
            tier, text = resolved
            meta_p = user_classes_dir(self.ctx.data_dir, uid) / cid / "meta.json"
            title = cid
            if meta_p.is_file():
                try:
                    title = str(
                        json.loads(meta_p.read_text("utf-8")).get("title") or cid
                    )
                except (OSError, ValueError):
                    title = cid
            sources_to_extract.append(
                {
                    "source_id": f"class:{cid}",
                    "kind": "class",
                    "raw_id": cid,
                    "title": title,
                    "tier": tier,
                    "text": text,
                    "sha256": hashlib.sha256(f"{tier}:{text}".encode()).hexdigest(),
                }
            )

        mdir = self._materials_dir(uid, course_id)
        for mat in self._read_manifest(uid, course_id):
            ext_p = mdir / str(mat.get("extracted_file") or "")
            if not ext_p.is_file():
                continue
            try:
                txt = ext_p.read_text("utf-8").strip()
            except FileNotFoundError:
                continue
            if not txt:
                continue
            sources_to_extract.append(
                {
                    "source_id": f"material:{mat['id']}",
                    "kind": "material",
                    "raw_id": mat["id"],
                    "title": mat["name"],
                    "tier": "uploaded_material",
                    "text": txt,
                    "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
                }
            )

        if not sources_to_extract:
            raise RuntimeError("所有课次与课程资料均无可用内容，无法生成学期复习。")

        total = len(sources_to_extract)
        ctx.report_progress(0, total, "sources")
        cache_hits = 0
        extracted_entries: dict[int, dict[str, Any]] = {}

        def extract_one(
            idx: int, src: dict[str, Any]
        ) -> tuple[int, dict[str, Any], bool]:
            sid = src["source_id"]
            digest = src["sha256"]
            cached = cache.get(sid)
            if (
                isinstance(cached, dict)
                and cached.get("sha256") == digest
                and isinstance(cached.get("points"), list)
                and cached["points"]
                and all(
                    isinstance(point, dict)
                    and {"topic", "summary", "category", "citation"} <= point.keys()
                    for point in cached["points"]
                )
            ):
                return (
                    idx,
                    {
                        "source_id": sid,
                        "kind": src["kind"],
                        "title": src["title"],
                        "tier": src["tier"],
                        "sha256": digest,
                        "cached": True,
                        "points": cached["points"],
                    },
                    True,
                )
            points = []
            for offset in range(0, len(src["text"]), 32000):
                prompt = (
                    f"来源标识：`{sid}`（标题：{src['title']}，来源层级：{src['tier']}）\n\n"
                    "请提取以下内容中的定义、定理、证明思路、例题与考核通知：\n\n"
                    f"{src['text'][offset : offset + 32000]}"
                )
                raw_resp = self._call_llm(
                    ctx,
                    role="semester_extract",
                    system_prompt=EXTRACT_SYSTEM_PROMPT,
                    user_prompt=prompt,
                    temperature=0.1,
                )
                points.extend(self._parse_points(raw_resp, sid))
            return (
                idx,
                {
                    "source_id": sid,
                    "kind": src["kind"],
                    "title": src["title"],
                    "tier": src["tier"],
                    "sha256": digest,
                    "cached": False,
                    "points": points,
                },
                False,
            )

        with ThreadPoolExecutor(
            max_workers=min(ctx.quota.get("llm", 1), total)
        ) as pool:
            futures = [
                pool.submit(extract_one, idx, src)
                for idx, src in enumerate(sources_to_extract)
            ]
            try:
                for fut in as_completed(futures):
                    if ctx.is_cancelled() or self._closed:
                        return
                    idx, entry, hit = fut.result()
                    extracted_entries[idx] = entry
                    cache_hits += int(hit)
                    ctx.report_progress(len(extracted_entries), total, "sources")
            finally:
                for future in futures:
                    future.cancel()

        for entry in extracted_entries.values():
            cache[entry["source_id"]] = {
                key: entry[key] for key in ("sha256", "title", "tier", "points")
            }
        _save_json(cache_file, cache)

        ordered_sources = [extracted_entries[i] for i in sorted(extracted_entries)]
        index_data = {
            "course_id": course_id,
            "sources": ordered_sources,
            "skipped_classes": skipped_classes,
            "cache_hits": cache_hits,
        }
        ctx.workspace.path("knowledge_index.json").write_text(
            json.dumps(index_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        md_lines = [
            f"# 课程 `{course_id}` 全学期知识点索引",
            "",
            f"- 已汇总来源数：{len(ordered_sources)}（缓存复用 {cache_hits} 项）",
        ]
        if skipped_classes:
            md_lines.append(f"- 缺失材料已跳过课次：{', '.join(skipped_classes)}")
        md_lines.append("")
        for src in ordered_sources:
            md_lines.append(
                f"## `{src['source_id']}` — {src['title']}（来源层级：`{src['tier']}`）"
            )
            md_lines.append("")
            for pt in src["points"]:
                md_lines.append(
                    f"- **[{pt['category']}] {pt['topic']}**（引用：`{src['source_id']}@{pt['citation']}`）：{pt['summary']}"
                )
            md_lines.append("")
        ctx.workspace.path("knowledge_index.md").write_text(
            "\n".join(md_lines), encoding="utf-8"
        )

    # --------------------------- Step 2: `write` + `recall` Subagent Extension

    def _load_expanded_raw_window(
        self,
        ctx: StepContext,
        source_id: str,
        start_sec: float | None,
        end_sec: float | None,
    ) -> str:
        raw = source_id.strip()
        uid, course_id = ctx.user_id, ctx.scope.id
        if raw.startswith("material:"):
            mat_id = raw.split(":", 1)[1].strip()
            mdir = self._materials_dir(uid, course_id)
            for item in self._read_manifest(uid, course_id):
                if item.get("id") == mat_id or item.get("name") == mat_id:
                    ep = mdir / str(item.get("extracted_file") or "")
                    if ep.is_file():
                        return ep.read_text("utf-8")[:24000]
            return ""

        cid = raw.split(":", 1)[1].strip() if raw.startswith("class:") else raw
        scope = Scope(id=cid)
        if not any(spec.scope == scope for spec in ctx.workspace.reads):
            return ""
        records: list[dict[str, Any]] = []
        for stream, fname in (
            ("transcript", "transcript.jsonl"),
            ("visual", "visual.jsonl"),
        ):
            for row in read_log(
                ctx.workspace.path(fname, phase="prepare", scope=scope)
            ):
                if str(row.get("text") or "").strip():
                    records.append({**row, "stream": stream, "origin": cid})
        if records:
            records.sort(key=lambda r: (float(r.get("start") or 0), r["stream"]))
            if start_sec is not None or end_sec is not None:
                lo = max(0.0, float(start_sec or 0.0) - 90.0)
                hi = float(end_sec if end_sec is not None else (lo + 360.0)) + 90.0
                windowed = [
                    r
                    for r in records
                    if float(r.get("start") or 0.0) <= hi
                    and float(r.get("end") or r.get("start") or 0.0) >= lo
                ]
                records = windowed
            return render(records)[:24000]

        fallback = self._resolve_class_best_source(ctx, cid)
        return fallback[1][:24000] if fallback else ""

    def _handle_recall_tool(self, context: dict[str, Any]) -> dict[str, Any]:
        sid = context.get("owner_session_id") or context["session_id"]
        with self._lock:
            ctx = self._active_sessions.get(sid)
        if ctx is None or ctx.user_id != require_user_id() or ctx.is_cancelled():
            raise PermissionError("Inactive semester session")

        params = context.get("parameters") or {}
        source_id = str(params.get("source_id") or "").strip()
        query = str(params.get("query") or "").strip()
        start_sec = params.get("start_sec")
        end_sec = params.get("end_sec")
        if not source_id or not query:
            return {
                "content": [{"type": "text", "text": "缺少 source_id 或 query 参数"}],
                "isError": True,
            }

        raw_window = self._load_expanded_raw_window(
            ctx,
            source_id,
            float(start_sec) if start_sec is not None else None,
            float(end_sec) if end_sec is not None else None,
        )
        if not raw_window:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"未找到 `{source_id}` 的原始记录窗口，请依据已有知识点索引归纳。",
                    }
                ],
                "details": {"source_id": source_id, "found": False},
            }

        # Dispatch dedicated fixed-system-prompt subagent (`semester_recall`)
        sub_prompt = (
            f"查询来源：`{source_id}`\n"
            f"核查问题：{query}\n\n"
            f"## 展开的原始记录窗口\n\n{raw_window}"
        )
        answer = self._call_llm(
            ctx,
            role="semester_recall",
            system_prompt=RECALL_SUBAGENT_SYSTEM_PROMPT,
            user_prompt=sub_prompt,
            temperature=0.1,
        )
        return {
            "content": [{"type": "text", "text": answer.strip() or "原始记录未提及。"}],
            "details": {"source_id": source_id, "found": True},
        }

    def _run_write(
        self, ctx: StepContext, course_id: str, instruction: str | None
    ) -> None:
        files = {
            "knowledge_index.md": ctx.workspace.path("knowledge_index.md"),
            "knowledge_index.json": ctx.workspace.path("knowledge_index.json"),
        }
        readonly = tuple(files)
        target = ctx.workspace.path("note_semester_review.md")
        if not target.is_file():
            target.write_text("# 学期复习总纲\n\n", encoding="utf-8")
        files["note_semester_review.md"] = target

        review_enabled = bool(self.settings.get("notes.review_enabled"))
        review_cfg = None
        if review_enabled:
            review_cfg = {
                "prompt": "核对 note_semester_review.md 是否按知识体系完整、准确地覆盖了 knowledge_index.md 的核心专题．",
                "role": "semester_review",
                "system": SEMESTER_REVIEW_SYSTEM_PROMPT,
                "maxRounds": int(self.settings.get("notes.review_max_rounds") or 0),
                "targets": ["note_semester_review.md"],
                "sources": ["knowledge_index.md"],
            }

        prompt = (
            "请依据 `knowledge_index.md` 与 `knowledge_index.json` 撰写知识体系式学期复习总纲，并保存到 `note_semester_review.md`．"
            "遇到前提条件、关键推导或细节需核实时，请调用 `recall` 工具派出子代理回看原始记录．"
        )
        if instruction:
            prompt = f"{instruction}\n\n{prompt}"
        if review_cfg:
            prompt += "\n保存文稿后调用 request_review，确保审阅通过．"

        with self._lock:
            if self._closed or ctx.is_cancelled():
                raise RuntimeError("Semester review cancelled")
            session = self.agent.create_session(
                f"course-{course_id}-semester",
                class_id=course_id,
                scope_kind="course",
                user_id=ctx.user_id,
                workspace=FileWorkspace(files, readonly=readonly),
                role="semester_writer",
                system_prompt=SEMESTER_WRITER_SYSTEM_PROMPT,
                tools=[*list(AgentToolName), "recall"],
                meta={
                    "phase": "semester",
                    "step_id": "write",
                    **({"review": review_cfg} if review_cfg else {}),
                },
            )
            self._active_sessions[session.id] = ctx

        def cancel():
            with user_context(ctx.user_id):
                self.agent.cancel(session.id)

        remove_cancel = ctx.on_cancel(cancel)

        def on_event(event):
            if ctx.is_cancelled():
                self.agent.cancel(session.id)
            if event.type == AgentEventType.FILE:
                self.ctx.events.emit(
                    "reader.updated",
                    user_id=ctx.user_id,
                    scope_kind="course",
                    course_id=course_id,
                    class_id=course_id,
                )

        try:
            res = self.agent.run(session.id, prompt, on_event=on_event)
            if ctx.is_cancelled() or self._closed:
                raise RuntimeError("Semester review cancelled")
            if res.error:
                raise RuntimeError(res.error)
            if review_cfg and not res.review_passed:
                raise RuntimeError("学期复习文稿未通过审阅")
            body = target.read_text("utf-8")
            if not any(
                ln.strip() and not ln.lstrip().startswith("#")
                for ln in body.splitlines()
            ):
                raise RuntimeError("The semester review agent produced no body text")
            self.ctx.events.emit(
                "reader.updated",
                user_id=ctx.user_id,
                scope_kind="course",
                course_id=course_id,
                class_id=course_id,
            )
        finally:
            remove_cancel()
            with self._lock:
                self._active_sessions.pop(session.id, None)
            self.agent.close(session.id)

    def status(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        c_scope = Scope(kind="course", id=course_id)
        phase = next(
            (
                p
                for p in self.ctx.scheduler.user_snapshot(uid).phases
                if p.scope == c_scope and p.phase == "semester"
            ),
            None,
        )
        published = PhaseWorkspace(
            self.ctx.data_dir, c_scope, "semester", user_id=uid
        ).resolve("note_semester_review.md")
        return {
            "course_id": course_id,
            "has_published": published.is_file(),
            "phase": phase.model_dump() if phase else None,
            "materials": self._read_manifest(uid, course_id)
            if self.ctx.can("semester.material.read")
            else [],
        }

    def stop(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        self.ctx.scheduler.cancel_phase(
            Scope(kind="course", id=course_id), "semester", user_id=uid
        )
        return {"ok": True}
