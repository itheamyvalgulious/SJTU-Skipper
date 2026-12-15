"""Course-level Semester Review plugin (`Scope(kind="course", id=course_id)`, phase `semester`).

Features:
- Course material upload/list/delete and Canvas courseware sync (`.md`, `.txt`, `.pdf`, `.pptx`, `.docx`)
  stored under `users/<uid>/courses/<course_id>/materials/` (outside `phases/`).
- Missing-source class detection & optional date-range filtering: automatically schedules
  `(uid, class:<cid>, "prepare")` with `auto_note=False` and attaches cross-scope `await` dependencies.
- `write`: mounts all class sources (`classes/...`) and extracted materials (`materials/...`) directly
  into the agent workspace alongside `sources_manifest.md` (without truncation), guiding `semester_writer`
  to use OMP subagents (`spawn_subagent` / `wait_subagent`) in parallel for full knowledge-point extraction
  before synthesizing `note_semester_review.md`, and guiding `semester_review` to use parallel sampling
  subagents (~25 checkpoints) to verify >=90% knowledge coverage at 0.1 significance.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from contextlib import suppress
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from core.agent_extensions import (
    AgentCompletionHook,
    AgentExtension,
    AgentExtensionTool,
)
from core.agent_types import AgentEventType, AgentToolName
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

from .render_check import check_markdown_render_tool, require_render_check

ALLOWED_MATERIAL_EXTENSIONS = frozenset(
    {".md", ".txt", ".tex", ".pdf", ".pptx", ".docx"}
)
_CALENDAR_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
# Course-local timezone for calendar-day semantics. Portal/Canvas wall-clock
# times are Shanghai time; calendar dates are never derived from the server
# or browser local timezone.
_COURSE_TZ = ZoneInfo("Asia/Shanghai")
_CLASS_ID_DATE_RE = re.compile(r"-(\d{4})(\d{2})(\d{2})-\d{4}$")
_SLIDE_XML_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_PPTX_TEXT_TAG = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"
_DOCX_PARA_TAG = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
_DOCX_TEXT_TAG = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"

SEMESTER_WRITER_SYSTEM_PROMPT = r"""你负责把一门课程选定范围内的多课次笔记/原始记录与课程课件/资料整合为一份**知识体系式**学期复习总纲 `note_semester_review.md`．

### 工作区文件布局
- `sources_manifest.md`（只读）：列出全部已挂载的课次文件与课程课件/资料的完整相对路径、标题、日期与规模．
- `classes/<课次ID>/...`（只读）：各课次的完整笔记（`note_knowledge.md`）、分段笔记（`chunks/*/note_knowledge.md`）及完整原始转写/板书记录（`raw_log.md`，未截断）．
- `materials/<文件名>.md`（只读）：全部上传及从 Canvas 同步的课件/资料提取正文（完整保留，未截断）．
- `note_semester_review.md`（可写）：最终输出的知识体系式学期复习总纲．

### 推荐工作流（并行子代理提取 → 知识体系成稿 → 渲染自检）
1. **Stage 1：只读清单 → 立即用 `spawn_subagent` 并行提取知识点**
   - **第一步只读取 `sources_manifest.md`**，掌握全部课次文件与课件/作业文件清单与字数规模．**严禁在派发子代理前由主代理自己反复 `read`/`grep` 原始源文件**（避免主上下文提前膨胀、拖慢后续生成速度）．
   - 将清单中的**全部**课次（`classes/...`）与课件/作业/习题文件（`materials/...`）按 `sources_manifest.md` 中的字数尽量均衡地划分为若干独立组（避免将多份数万字的大体积文件集中分配给同一个子代理；对篇幅特别长的参考资料可单独分组提取核心结论），立即调用 `spawn_subagent` 并行派发多个子代理（`semester_assistant`）同时通读各自负责的源文件，完整提取其中的全部定义、定理（含完整前提条件）、证明核心思路与关键推导、典型例题、作业/习题与解答、易错反例及考核要求，并通过 `wait_subagent` 回收全部子代理结果．
   - 笔记中的 `{+…+}` 和 `::: fill` 表示课堂内容补充，`::: extra` 表示课外补充．提取与合并时必须保留补充内容的归属标注，不得把补充或无来源内容当作教师原话讲授．
2. **Stage 2：严控单次篇幅，逐章增量成稿**
   - 综合全部子代理返回的知识点，按**学科知识体系**重构章节（如基础定义与概念 → 核心定理体系与完整证明 → 典型解题/证明方法与技巧 → 综合例题、作业精解与易错反例 → 考试重点与课程要求），严禁按「第 1 节课、第 2 节课」拼成流水账！
   - **严防上下文膨胀与单次长写入超时**：`wait_subagent` 回收子代理后，**严禁一次性把全部子代理完整报告都读入主上下文并在单次 `write` 中输出超长全文**（极易导致单次流式生成超过 600 秒超时断连）．必须严格分步执行：
     1. 先用一次简短的 `write` 仅写入 `note_semester_review.md` 的文档总标题、全学期符号总表框架与各章目录骨架（约 500～1500 字即可，快速落盘）；
     2. 随后**逐章/逐小节**增量成稿：每轮仅按需 `read` 当前章节所需的 1～2 份子代理报告，再通过 `edit` **每次仅补充一个章节或一个核心小节（严格控制在约 2000～4000 字以内）**，分多轮依次写完全部章节、定理证明、习题精解与文末汇总；若对个别细节存疑，只小范围 `read`/`grep` 核实．
   - **纯粹知识体系（严禁闲话与元叙述）**：严禁把与学科知识无关的闲聊、轶事、笑话、教师个人经历或观点、文学式赞誉或修饰性语录写入总纲；不得写入课件排版/版本差异说明（如幻灯片动画控制命令差异）或文稿生成过程元叙述（如自述「经核验本稿未含补充标记」等）．若资料包含考核规则或考试范围，仅在文末附录简明概括核心要求．
   - **定理证明完整性与「证明思路」要求**：用流畅、完整、自洽的中文句子阐述论证过程，严禁把证明或推导压缩成零散堆砌的公式片段．对每个核心定理、命题、引理及重要推论，不得只列结论，也不得写「证明略」「留给学生」「见教材」「显然」敷衍跳过；必须先用 1～3 句清晰中文阐明**证明思路**（核心想法、构造动机与各步衔接），再给出**完整、可核验的逐步推导**．当原始资料省略证明或跳过关键步骤时，须依据课程中的标准定义、已知定理与可核验推导独立补全，并用 `::: fill` … `:::`（整段、列表或行间公式）或 `{+…+}`（行内短语）清晰标出独立补全部分，不得与原始讲授混淆．
   - **作业与习题处理规范（严禁只抄题）**：资料中包含作业、习题或思考题时，严禁只罗列题干而不作解答或方法归纳．应将代表性习题归并到对应知识专题或专门的题型归纳小节（同类题目可合并提炼，不必机械重复），按**「题目 → 解题思路与方法归纳 → 关键步骤与完整解答」**组织，并总结常见题型、核心技巧与易错点．若原始资料只给题干未给解答，须独立推导解题思路与完整解答，并用 `::: fill` … `:::` 标出独立补全的思路与解答；若个别原始文件存在明确缺字或不可读残段，简明注明缺损位置即可，不得将残缺乱码混入正常推导．
   - 合并跨课次与跨课件的重复定义，统一全学期符号体系，梳理定理之间的逻辑依赖关系，在每个核心专题末尾标注来源课次/课件引用（如 `（来源：课次 <标题/日期> / 课件 <文件名>）`）．
3. **Stage 3：Markdown 与 KaTeX 渲染规范及强制自检**
   - 行内公式只用 `$...$`（外侧与中文/英文之间空一格，紧邻标点时不加空格）；行间公式只用 `$$`，起止 `$$` 必须**单独占一行**、前后各留一个空行、内部不得有空行；严禁使用 `\[`、`\]`、`\\(`、`\\)`．
   - 仅使用标准 KaTeX 支持的 LaTeX 命令：严禁照搬源 LaTeX 导言区中的自定义宏或幻灯片排版命令，所有自定义算子必须改写为标准写法（如 `\operatorname{...}`、`\mathrm{...}`）．
   - 在多行公式环境（如 `cases`、`aligned` 等）换行符 `\\` 后若紧跟方括号表达式 `[...]`，严禁直接写成 `\\[...]`（会被 KaTeX 误解析为行距参数），须写作 `\\ {[...]}` 或使用标准数学记号（如 `\lfloor ... \rfloor`）．
   - Markdown 表格单元格内的 `$...$` 中避免使用原始 `|` 或 `\|`（GFM 表格会先转义竖线），应改用 `\mid`、`\parallel`、`\Vert` 等标准命令．
   - 确保代码块、`::: fill`、`::: extra`、`{+…+}` 与脚注定义 `[^id]:` 配对闭合且不嵌套．
   - **提交审阅前强制自检**：完成写作或修订后、调用 `request_review` 前，必须调用 `check_markdown_render(path="note_semester_review.md")`，逐一修复所有报错直至 `error_count == 0`．"""

SEMESTER_ASSISTANT_SYSTEM_PROMPT = r"""你是学期复习管线的并行只读资料分析助手（角色 `semester_assistant`）．
主写作代理为你分配了一组课次文件（`classes/...`）或课程课件/资料（`materials/...`），所有原始文件均已完整挂载在当前工作区中．
请遵循以下准则：
1. 使用 `read` / `grep` / `glob` 高效通读分配给你的每个源文件：单次 `read` 尽量读取较大区间并可同批并行多个独立 `read`，切勿逐小段机械翻页；若遇到数万字以上的长篇参考文献或教材，优先借助 `grep` 与章节结构提取目录、摘要、核心定义/定理/结论及与本课程直接相关的要点，避免陷入数百次低效翻页循环．
2. 全面提取全部核心概念、定义、定理及其**完整前提条件**、**证明的核心思路（构造动机/关键引理）与主要推导步骤**（若源文件省略证明或写「留给学生/见教材」，明确标记待补全）、典型例题与解答、**作业/习题题干与已有解答（未附解答者明确标记待补解）**、易错反例及核心考核要求．
3. 若分配的多份文件明显为同一讲义或文档的近似重复版本（如带动画停顿版与静版、修订前后版本），只需以信息最完整的一版为准合并提取一次，切勿重复摘录两遍，也不要记录版式或动画控制命令差异．
4. 自动过滤与学科知识无关的闲聊、轶事、笑话、修饰性评价语录以及幻灯片动画/版本差异等排版琐事，不要把这些噪音带回主代理．
5. 保留 `{+…+}` / `::: fill`（课堂内容补充）和 `::: extra`（课外补充）的归属标注，不得将补充内容误作教师课堂讲授．
6. 为每条知识点注明精确的文件路径与定位（如时间段、章节、Slide/Page 编号），输出结构清晰、高信息密度的知识点摘要供主代理整合成稿；不要擅自修改 `note_semester_review.md`．"""

SEMESTER_REVIEW_SYSTEM_PROMPT = r"""你是学期复习总纲独立审阅者（角色 `semester_review`），只读核对工作区内的 `sources_manifest.md`、`classes/...`、`materials/...` 与 `note_semester_review.md`．

### 审阅流程（渲染工具检查 + 并行统计抽查 + 深度质量审查）
1. **强制自动化 Markdown 与 KaTeX 渲染检查（第一步必做）**：
   - 必须首先对 `note_semester_review.md` 调用 `check_markdown_render(path="note_semester_review.md")`．
   - 只要 `error_count > 0`（任何 KaTeX 解析报错、非独立成行的 `$$`、表格内公式管道符冲突、`\[`/`\]`/`\(`/`)` 定界符、正文泄漏原始排版命令或未闭合的标记），必须逐条定位对应行号写入 `findings`（P1/P2），且不得判 `correct: true`．
2. **并行统计抽查知识点覆盖率（约 25 处抽样检验）**：
   - 读取 `sources_manifest.md` 了解全部课次与课件范围．按统计抽样原理（若真实覆盖率 $< 90\%$，抽取 25 处全部命中的概率 $< 0.9^{25} \approx 0.072 < 0.1$，可满足 0.1 显著性水平检验），请在全部 `classes/...` 与 `materials/...` 源文件中**均匀且分散地抽取约 25 处关键知识点**（覆盖不同源文档的前中后段，涵盖定义、定理前提与证明、重要公式、典型例题、作业题与考核要求）．
   - 使用 `spawn_subagent` 将这约 25 处抽查任务拆分给多个只读抽查子代理（`semester_assistant`）并行核对，并通过 `wait_subagent` 汇总全部核对报告．
3. **深度内容质量与规范审查（以下情况均应判 `correct: false`）**：
   - **P1/P2（定理缺证明或缺证明思路）**：核心定理、命题、引理或重要推论只列结论不写证明，出现「证明略」「留给学生」「见教材」等敷衍表述，或证明过程仅有零散数学式堆砌而缺乏清晰的「证明思路」阐释与连贯推导．
   - **P1/P2（作业/习题只抄题不解答）**：包含作业或习题时只罗列题干而未给出解题思路、关键步骤/完整解答与题型方法总结（注：原文件明确乱码/截断的个别残题除外，但不得把乱码混作有效解答）．
   - **P2（闲话或元叙述混入）**：总纲中混入与学科知识无关的闲聊、轶事、修饰性人物评价语录、幻灯片排版版本差异说明或文稿自检/生成过程元叙述．
   - **P1/P2（结构与归属错误）**：按课次流水账拼凑而非学科知识体系组织；遗漏必要前提或公式错误；独立补全的证明/解答未用 `::: fill`/`{+…+}` 标出或把补充内容误作教师原话．
4. 最终只输出严格 JSON：
{"correct": true, "explanation": "包含渲染检查结果、抽查25处覆盖情况与质量审查结论在内的1-2句总体依据", "confidence": 0.9, "findings": []}
每项 finding 必须包含 `title`、`body`、`priority`（0-3 整数）、`confidence`（0-1）、`file_path`（`"note_semester_review.md"`）、`line_start`、`line_end`（均 >= 1 且 `line_end >= line_start`）．"""

SEMESTER_REVIEW_ASSISTANT_SYSTEM_PROMPT = r"""你是学期复习总纲审阅阶段的并行抽查子代理（角色 `semester_assistant`），只读核验主审阅代理分配的抽查知识点．
请逐项执行：
1. 严格聚焦主审阅代理分配给你的抽查点，使用 `grep` 与小范围 `read` 精准定位对应源文件片段及 `note_semester_review.md` 中的对应段落，避免通读无关整篇文件、重复副本或反复核对同一已完成条目．
2. 在 `note_semester_review.md` 中全面核验对应内容：
   - 覆盖与准确性：是否遗漏、定义/定理前提是否完整、公式与符号是否正确、补充内容（`{+…+}`/`::: fill`/`::: extra`）归属是否清晰；
   - 证明质量：涉及定理/命题/推论时，是否先给出清晰的「证明思路」并附带完整可核验的推导，是否存在「留给学生/证明略」或碎片化公式堆砌；
   - 习题解答与纯净度：涉及作业/习题时，是否提供解题思路与完整解答（而非只列题干）；对应章节是否夹杂与知识无关的闲话、轶事或元叙述．
3. 分配的抽查点核验完毕后立即整理结论并结束输出（逐条注明通过 / 遗漏 / 质量缺陷，若存在问题附 `note_semester_review.md` 行号与具体修改建议），切勿继续发散检索．"""


def _safe_filename(name: str) -> str:
    base = Path(name or "material.txt").name.strip()
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base)
    return cleaned or "material.txt"


def _extract_pptx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            slide_entries: list[tuple[int, str]] = []
            for name in archive.namelist():
                match = _SLIDE_XML_RE.match(name)
                if match:
                    slide_entries.append((int(match.group(1)), name))
            slide_entries.sort(key=lambda item: item[0])
            slides: list[str] = []
            for slide_num, entry_name in slide_entries:
                root = ET.fromstring(archive.read(entry_name))
                texts = [
                    elem.text.strip()
                    for elem in root.iter(_PPTX_TEXT_TAG)
                    if elem.text and elem.text.strip()
                ]
                if texts:
                    slides.append(f"### Slide {slide_num}\n\n" + "\n".join(texts))
            return "\n\n".join(slides).strip()
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
        raise ValueError(f"无法解析 PPTX 文件：{exc}") from exc


def _extract_docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                return ""
            root = ET.fromstring(archive.read("word/document.xml"))
            paragraphs: list[str] = []
            for para in root.iter(_DOCX_PARA_TAG):
                parts = [
                    elem.text
                    for elem in para.iter(_DOCX_TEXT_TAG)
                    if elem.text
                ]
                line = "".join(parts).strip()
                if line:
                    paragraphs.append(line)
            return "\n\n".join(paragraphs).strip()
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
        raise ValueError(f"无法解析 DOCX 文件：{exc}") from exc


def _decode_text_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_material_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_MATERIAL_EXTENSIONS:
        raise ValueError(
            f"不支持的资料格式 {ext!r}，仅支持 .md、.txt、.tex、.pdf、.pptx、.docx"
        )
    if ext in {".md", ".txt", ".tex"}:
        return _decode_text_bytes(data).strip()
    if ext == ".pptx":
        return _extract_pptx_text(data)
    if ext == ".docx":
        return _extract_docx_text(data)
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


def _calendar_date_dict(value: date | None) -> dict[str, int] | None:
    """Structured wire/meta form of a calendar date (never a bare string)."""
    if value is None:
        return None
    return {"year": value.year, "month": value.month, "day": value.day}


def _parse_calendar_date(value: Any, field: str) -> date | None:
    """Parse a user-supplied calendar date into a ``datetime.date``.

    Accepts a date object, a structured ``{"year", "month", "day"}`` mapping,
    or a legacy strictly zero-padded ``YYYY-MM-DD`` string (kept only as an
    input-compatibility shim; everything stored/emitted is structured).
    Datetimes are rejected: a calendar date has no time and no timezone.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        raise ValueError(f"{field} 应为日历日期（年-月-日），不能是时刻")  # noqa: TRY004 - API contract maps ValueError to 400.
    if isinstance(value, date):
        return value
    if isinstance(value, dict):
        try:
            return date(int(value["year"]), int(value["month"]), int(value["day"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{field} 日期无效（年-月-日结构不合法）") from exc
    text = str(value).strip()
    if not text:
        return None
    match = _CALENDAR_DATE_RE.match(text)
    if not match:
        raise ValueError(f"{field} 日期格式无效，应为 YYYY-MM-DD")
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError as exc:
        raise ValueError(f"{field} 日期无效（不存在这一天）") from exc


def _calendar_date_or_none(value: Any) -> date | None:
    """Tolerant variant for restoring persisted meta (legacy rows)."""
    try:
        return _parse_calendar_date(value, "日期")
    except ValueError:
        return None


def _class_date_from_value(raw: Any) -> date | None:
    """Calendar date (course-local) of a stored class timestamp, if valid.

    Tz-aware instants convert to Asia/Shanghai first; naive portal/Canvas
    wall-clock times contribute their own Y/M/D parts unchanged (no server
    local timezone is ever consulted). Invalid candidates yield None so the
    next candidate can be tried.
    """
    if raw is None:
        return None
    if isinstance(raw, datetime):
        if raw.tzinfo is not None:
            return raw.astimezone(_COURSE_TZ).date()
        return raw.date()
    if isinstance(raw, (date, dict)):
        return _calendar_date_or_none(raw)
    text = str(raw).strip()
    if not text:
        return None
    match = _CALENDAR_DATE_RE.match(text)
    if match:
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(_COURSE_TZ).date()
    return parsed.date()


def _extract_class_date(meta: dict[str, Any], cid: str) -> date | None:
    candidates: list[Any] = [meta.get("class_begin")]
    parts = meta.get("recording_parts")
    if isinstance(parts, list) and parts and isinstance(parts[0], dict):
        candidates.append(parts[0].get("begin"))
    candidates.append(meta.get("date"))
    for raw in candidates:
        found = _class_date_from_value(raw)
        if found is not None:
            return found
    id_match = _CLASS_ID_DATE_RE.search(str(cid or ""))
    if id_match:
        y, m, d = id_match.groups()
        try:
            return date(int(y), int(m), int(d))
        except ValueError:
            return None
    return None


def _format_date_range_label(
    start_date: date | None, end_date: date | None
) -> str | None:
    if not start_date and not end_date:
        return None
    return f"{start_date.isoformat() if start_date else '开始'} ~ {end_date.isoformat() if end_date else '至今'}"


def _normalize_instant_utc(value: Any) -> str:
    """Canonical UTC ISO-8601 form of an upstream timestamp for dedupe.

    Naive values follow the codebase-wide convention of assuming UTC (the
    Canvas API returns aware ``Z`` timestamps). Unparsable values pass
    through unchanged so equality fallbacks keep working.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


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

    def sync_canvas_materials(
        self, course_id: str, *, file_ids: list[int] | None = None
    ) -> dict[str, Any]:
        return self._plugin.sync_canvas_materials(course_id, file_ids=file_ids)

    def generate(
        self,
        course_id: str,
        *,
        instruction: str | None = None,
        class_ids: list[str] | None = None,
        start_date: Any = None,
        end_date: Any = None,
        auto_sync_canvas: bool = True,
    ) -> dict[str, Any]:
        return self._plugin.generate(
            course_id,
            instruction=instruction,
            class_ids=class_ids,
            start_date=start_date,
            end_date=end_date,
            auto_sync_canvas=auto_sync_canvas,
        )

    def status(self, course_id: str) -> dict[str, Any]:
        return self._plugin.status(course_id)

    def stop(self, course_id: str) -> dict[str, Any]:
        return self._plugin.stop(course_id)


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

        ctx.llm.register_role(self.id, "semester_writer", "学期复习写作")
        ctx.llm.register_role(
            self.id,
            "semester_assistant",
            "学期复习助手",
            default_selector="@semester_writer",
        )
        ctx.llm.register_role(self.id, "semester_review", "学期复习审阅")

        render_tool = AgentExtensionTool(
            name="check_markdown_render",
            label="Markdown 与公式渲染检查",
            description=(
                "只读检查一个授权 Markdown 文件的 KaTeX 数学公式、行间公式格式、表格与补充标记渲染，"
                "返回含行号与错误详情的 JSON 报告．"
            ),
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string", "minLength": 1}},
                "required": ["path"],
                "additionalProperties": False,
            },
            handler=check_markdown_render_tool,
        )
        self.agent.register_extension(
            self.id,
            AgentExtension(
                id="render_check_writer",
                roles=("semester_writer",),
                tools=(render_tool,),
            ),
        )
        self.agent.register_extension(
            self.id,
            AgentExtension(
                id="render_check_review",
                roles=("semester_review",),
                tools=(render_tool,),
                completion_hooks=(
                    AgentCompletionHook(
                        id="render_check",
                        handler=require_render_check,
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
                course_name=record.meta.get("course_name"),
                start_date=_calendar_date_or_none(record.meta.get("start_date")),
                end_date=_calendar_date_or_none(record.meta.get("end_date")),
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

    def _resolve_course_name(self, uid: str, course_id: str) -> str:
        cid = str(course_id or "").strip()
        if not cid:
            return ""
        input_svc = self.ctx.service("input")
        if input_svc is not None:
            with user_context(uid), suppress(Exception):
                name = str(input_svc.get_course_name(cid) or "").strip()
                if name and name != cid:
                    return name
        db = self.ctx.service("central_db")
        if db is not None:
            with suppress(Exception):
                for scope in db.list_scopes(uid, scope_kind="course"):
                    if scope.get("scope_id") == cid:
                        meta = scope.get("meta")
                        if isinstance(meta, dict):
                            name = str(meta.get("name") or "").strip()
                            if name:
                                return name
        return cid

    def list_materials(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        return {
            "course_id": course_id,
            "materials": self._read_manifest(uid, course_id),
        }

    def _store_material(
        self,
        uid: str,
        course_id: str,
        filename: str,
        content: bytes,
        *,
        extra_meta: dict[str, Any] | None = None,
        replace_canvas_file_id: int | None = None,
        dedup_sha256: bool = False,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        if not content:
            raise ValueError("上传资料内容不能为空")
        safe_name = _safe_filename(filename)
        extracted = extract_material_text(safe_name, content)
        if not extracted:
            raise ValueError("未能从上传文件中提取到有效文本内容")

        self._register_course_scope(uid, course_id)
        sha256 = hashlib.sha256(extracted.encode("utf-8")).hexdigest()
        with self._lock:
            manifest = self._read_manifest(uid, course_id)
            if dedup_sha256 and any(
                item.get("sha256") == sha256
                and item.get("canvas_file_id") != replace_canvas_file_id
                for item in manifest
            ):
                return None, manifest

        mat_id = f"mat_{uuid4().hex[:10]}"
        mdir = self._materials_dir(uid, course_id)
        mdir.mkdir(parents=True, exist_ok=True)

        raw_rel = f"{mat_id}_{safe_name}"
        ext_rel = f"{mat_id}.extracted.md"

        entry: dict[str, Any] = {
            "id": mat_id,
            "name": safe_name,
            "filename": safe_name,
            "size_bytes": len(content),
            "char_count": len(extracted),
            "sha256": sha256,
            "raw_file": raw_rel,
            "extracted_file": ext_rel,
            "created_at": time.time(),
            **(extra_meta or {}),
        }
        with self._lock:
            manifest = self._read_manifest(uid, course_id)
            if replace_canvas_file_id is not None:
                kept: list[dict[str, Any]] = []
                for old in manifest:
                    if old.get("canvas_file_id") == replace_canvas_file_id:
                        for key in ("raw_file", "extracted_file"):
                            fname = old.get(key)
                            if fname:
                                (mdir / str(fname)).unlink(missing_ok=True)
                    else:
                        kept.append(old)
                manifest = kept
            manifest.append(entry)
            try:
                (mdir / raw_rel).write_bytes(content)
                (mdir / ext_rel).write_text(extracted, encoding="utf-8")
                self._write_manifest(uid, course_id, manifest)
            except Exception:
                (mdir / raw_rel).unlink(missing_ok=True)
                (mdir / ext_rel).unlink(missing_ok=True)
                raise
        return entry, manifest

    def upload_material(
        self, course_id: str, filename: str, content: bytes
    ) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        entry, manifest = self._store_material(uid, course_id, filename, content)
        return {
            "ok": True,
            "material": entry,
            "materials": manifest if self.ctx.can("semester.material.read") else [],
        }

    def sync_canvas_materials(
        self, course_id: str, *, file_ids: list[int] | None = None
    ) -> dict[str, Any]:
        uid = require_user_id()
        Scope(kind="course", id=course_id)
        input_svc = self.ctx.service("input")
        if input_svc is None or not str(course_id).isdigit():
            return {
                "ok": True,
                "available": False,
                "imported": 0,
                "skipped": 0,
                "failed": 0,
                "materials": self._read_manifest(uid, course_id),
                "errors": [],
            }
        with user_context(uid):
            has_token = bool(input_svc.has_canvas_token())
        if not has_token:
            return {
                "ok": True,
                "available": False,
                "imported": 0,
                "skipped": 0,
                "failed": 0,
                "materials": self._read_manifest(uid, course_id),
                "errors": [],
            }

        wanted = {int(fid) for fid in file_ids} if file_ids is not None else None
        with user_context(uid):
            remote_files = input_svc.list_course_files(course_id)

        manifest = self._read_manifest(uid, course_id)
        existing_by_fid = {
            int(item["canvas_file_id"]): item
            for item in manifest
            if item.get("canvas_file_id") is not None
        }

        candidates: list[dict[str, Any]] = []
        for rf in remote_files:
            if not isinstance(rf, dict) or rf.get("id") is None:
                continue
            fid = int(rf["id"])
            if wanted is not None and fid not in wanted:
                continue
            name = str(rf.get("name") or "")
            ext = Path(name).suffix.lower()
            if (
                rf.get("locked")
                or not rf.get("downloadable")
                or ext not in ALLOWED_MATERIAL_EXTENSIONS
            ):
                continue
            candidates.append(rf)

        # Deduplicate duplicate uploads (e.g., same filename & byte size in different folders),
        # preferring the shallower Canvas path and existing imported entries.
        skipped = 0
        deduped_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        for rf in candidates:
            fid = int(rf["id"])
            name = str(rf.get("name") or "")
            size = int(rf.get("size") or 0)
            key = (name.lower(), size)
            prev = deduped_by_key.get(key)
            if prev is None:
                deduped_by_key[key] = rf
                continue
            skipped += 1
            prev_fid = int(prev["id"])
            prev_depth = str(prev.get("path") or name).count("/")
            cur_depth = str(rf.get("path") or name).count("/")
            prefer_cur = (
                (fid in existing_by_fid and prev_fid not in existing_by_fid)
                or (
                    (fid in existing_by_fid) == (prev_fid in existing_by_fid)
                    and (cur_depth, str(rf.get("path") or name))
                    < (prev_depth, str(prev.get("path") or name))
                )
            )
            if prefer_cur:
                deduped_by_key[key] = rf

        to_download: list[dict[str, Any]] = []
        for rf in deduped_by_key.values():
            fid = int(rf["id"])
            updated_at = _normalize_instant_utc(rf.get("updated_at") or "")
            old = existing_by_fid.get(fid)
            old_updated_at = _normalize_instant_utc(old.get("canvas_updated_at") or "") if old is not None else ""
            if old is not None and old_updated_at and old_updated_at == updated_at:
                skipped += 1
                continue
            to_download.append(rf)

        imported = 0
        failed = 0
        errors: list[str] = []
        if to_download:
            meta_by_fid = {int(rf["id"]): rf for rf in to_download}
            with tempfile.TemporaryDirectory() as tmp_dir:
                with user_context(uid):
                    dl_result = input_svc.download_course_files(
                        course_id,
                        tmp_dir,
                        file_ids=list(meta_by_fid),
                    )
                for rec in dl_result.get("files") or []:
                    fid = int(rec.get("id") or 0)
                    rec_name = str(rec.get("name") or "material")
                    if rec.get("status") != "downloaded":
                        if rec.get("status") == "failed":
                            failed += 1
                            errors.append(
                                f"{rec_name}: {rec.get('message') or '下载失败'}"
                            )
                        continue
                    local_path = Path(str(rec.get("path") or ""))
                    if not local_path.is_file():
                        failed += 1
                        errors.append(f"{rec_name}: 下载文件不存在")
                        continue
                    try:
                        remote_meta = meta_by_fid.get(fid, {})
                        entry, _ = self._store_material(
                            uid,
                            course_id,
                            rec_name,
                            local_path.read_bytes(),
                            extra_meta={
                                "source": "canvas",
                                "canvas_file_id": fid,
                                "canvas_path": str(
                                    rec.get("canvas_path")
                                    or remote_meta.get("path")
                                    or rec_name
                                ),
                                "canvas_updated_at": _normalize_instant_utc(
                                    remote_meta.get("updated_at") or ""
                                ),
                            },
                            replace_canvas_file_id=fid,
                            dedup_sha256=True,
                        )
                        if entry is None:
                            skipped += 1
                        else:
                            imported += 1
                    except Exception as exc:
                        failed += 1
                        errors.append(f"{rec_name}: {exc}")

        self._register_course_scope(uid, course_id)
        return {
            "ok": True,
            "available": True,
            "imported": imported,
            "skipped": skipped,
            "failed": failed,
            "materials": self._read_manifest(uid, course_id)
            if self.ctx.can("semester.material.read")
            else [],
            "errors": errors,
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
        self,
        uid: str,
        course_id: str,
        explicit_ids: list[str] | None,
        *,
        load_remote: bool = False,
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
            if load_remote and explicit_ids is None:
                with user_context(uid), suppress(Exception):
                    input_svc.get_course_classes(course_id)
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
                                classes_by_id.setdefault(cid, dict(item))
                        elif str(item.get("course_id") or "") == str(course_id):
                            classes_by_id.setdefault(cid, dict(item))

        if explicit_ids is not None:
            for cid in explicit_ids:
                classes_by_id.setdefault(cid, {"class_id": cid, "course_id": course_id})

        discovered: list[dict[str, Any]] = []
        for cid, item in classes_by_id.items():
            entry = dict(item)
            entry.setdefault("class_id", cid)
            entry["date"] = _extract_class_date(entry, cid)
            discovered.append(entry)
        discovered.sort(key=lambda item: (item.get("date") or date.max, str(item["class_id"])))
        return discovered

    @staticmethod
    def _filter_classes_by_date(
        classes: list[dict[str, Any]],
        start_date: date | None,
        end_date: date | None,
    ) -> list[dict[str, Any]]:
        if not start_date and not end_date:
            return classes
        filtered: list[dict[str, Any]] = []
        for item in classes:
            cls_date = item.get("date")
            if not cls_date:
                continue
            if start_date and cls_date < start_date:
                continue
            if end_date and cls_date > end_date:
                continue
            filtered.append(item)
        return filtered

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
        start_date: Any = None,
        end_date: Any = None,
        auto_sync_canvas: bool = True,
    ) -> dict[str, Any]:
        uid = require_user_id()
        if self._closed:
            raise RuntimeError("The semester service is closed")
        course_scope = Scope(kind="course", id=course_id)
        norm_start = _parse_calendar_date(start_date, "开始日期")
        norm_end = _parse_calendar_date(end_date, "结束日期")
        if norm_start and norm_end and norm_start > norm_end:
            raise ValueError("开始日期不能晚于结束日期")

        self._register_course_scope(uid, course_id)

        canvas_sync: dict[str, Any] | None = None
        if auto_sync_canvas:
            try:
                canvas_sync = self.sync_canvas_materials(course_id)
            except Exception as exc:
                self.ctx.logger.warning(
                    "Canvas courseware auto-sync skipped for %s: %s", course_id, exc
                )

        discovered = self._discover_course_classes(
            uid, course_id, class_ids, load_remote=True
        )
        discovered = self._filter_classes_by_date(discovered, norm_start, norm_end)
        cids: list[str] = []
        for item in discovered:
            cid = Scope(id=str(item.get("class_id") or item.get("id") or "")).id
            if str(item.get("course_id") or course_id) != course_id:
                raise ValueError("The class does not belong to this course")
            cids.append(cid)
        materials = self._read_manifest(uid, course_id)
        if not cids and not materials:
            if norm_start or norm_end:
                raise ValueError(
                    "所选日期范围内暂无匹配课次，且当前无可用复习资料，请调整日期范围或上传资料。"
                )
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

        course_name = self._resolve_course_name(uid, course_id)
        date_range_label = _format_date_range_label(norm_start, norm_end)
        phase_title = (
            f"学期复习（{course_name}，{date_range_label}）"
            if date_range_label
            else f"学期复习（{course_name}）"
        )
        groups = self._build_groups(
            course_id,
            cids,
            instruction,
            user_id=uid,
            course_name=course_name,
            start_date=norm_start,
            end_date=norm_end,
        )
        record = self.ctx.scheduler.create_phase(
            course_scope,
            "semester",
            groups,
            user_id=uid,
            depends_on=await_deps,
            replace_completed=True,
            meta={
                "title": phase_title,
                "course_id": course_id,
                "course_name": course_name,
                "class_ids": cids,
                "auto_prepared_classes": auto_prepared,
                "instruction": instruction,
                "start_date": _calendar_date_dict(norm_start),
                "end_date": _calendar_date_dict(norm_end),
            },
        )
        return {
            "ok": True,
            "course_id": course_id,
            "course_name": course_name,
            "auto_prepared_classes": auto_prepared,
            "canvas_sync": canvas_sync,
            "phase": record.model_dump(),
        }

    def _build_groups(
        self,
        course_id: str,
        class_ids: list[str],
        instruction: str | None,
        *,
        user_id: str | None = None,
        course_name: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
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

        def write_quota(ctx: StepContext) -> dict[str, int]:
            limit = max(1, int(self.settings.get("notes.max_subagents") or 4))
            for pool in self.ctx.scheduler.list_pools():
                if pool["id"] == "llm":
                    return {"llm": 1 + min(max(0, pool["limit"] - 1), limit)}
            return {"llm": 1}

        write_group = StepGroupSpec(
            "write",
            (
                StepSpec(
                    "write",
                    lambda ctx: self._run_write(
                        ctx,
                        course_id,
                        class_ids,
                        instruction,
                        course_name=course_name,
                        start_date=start_date,
                        end_date=end_date,
                    ),
                    title="知识体系成稿与审阅",
                    reads=tuple(cross_reads),
                    writes=("note_semester_review.md",),
                    quota_fn=write_quota,
                    meta={"title": "知识体系成稿与审阅", "agent": True},
                ),
            ),
        )
        return [write_group]

    # ------------------------- Workspace Mounting & Parallel Agent Orchestration

    @staticmethod
    def _has_body_text(text: str) -> bool:
        return any(
            ln.strip() and not ln.lstrip().startswith("#")
            for ln in text.splitlines()
        )

    def _mount_workspace_sources(
        self,
        ctx: StepContext,
        course_id: str,
        class_ids: list[str],
        *,
        course_name: str,
        start_date: date | None,
        end_date: date | None,
    ) -> tuple[dict[str, Path], list[str]]:
        uid = ctx.user_id
        readonly_files: dict[str, Path] = {}
        skipped_classes: list[str] = []
        class_manifest_lines: list[str] = []
        material_manifest_lines: list[str] = []

        for cid in class_ids:
            c_scope = Scope(kind="class", id=cid)
            meta_p = user_classes_dir(self.ctx.data_dir, uid) / cid / "meta.json"
            meta: dict[str, Any] = {}
            if meta_p.is_file():
                try:
                    loaded = json.loads(meta_p.read_text("utf-8"))
                    if isinstance(loaded, dict):
                        meta = loaded
                except (OSError, ValueError):
                    meta = {}
            title = str(meta.get("title") or cid)
            _cls_date = _extract_class_date(meta, cid)
            cls_date = _cls_date.isoformat() if _cls_date else "未知日期"
            mounted_for_class: list[str] = []

            full_note = ctx.workspace.path("note_knowledge.md", phase="note", scope=c_scope)
            if full_note.is_file():
                full_txt = full_note.read_text("utf-8").strip()
                if self._has_body_text(full_txt):
                    logical = f"classes/{cid}/note_knowledge.md"
                    readonly_files[logical] = full_note
                    mounted_for_class.append(
                        f"  - `{logical}`（完整笔记，{len(full_txt)} 字）"
                    )

            chunk_dir = ctx.workspace.path("chunks", phase="prepare", scope=c_scope)
            if chunk_dir.is_dir():
                for chunk_note in sorted(chunk_dir.glob("*/note_knowledge.md")):
                    if not chunk_note.is_file():
                        continue
                    chunk_txt = chunk_note.read_text("utf-8").strip()
                    if not chunk_txt:
                        continue
                    chunk_id = chunk_note.parent.name
                    logical = f"classes/{cid}/chunks/{chunk_id}/note_knowledge.md"
                    readonly_files[logical] = chunk_note
                    mounted_for_class.append(
                        f"  - `{logical}`（分段笔记，{len(chunk_txt)} 字）"
                    )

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
                raw_text = render(records)
                raw_path = ctx.workspace.path(f"_mounted/classes/{cid}/raw_log.md")
                raw_path.parent.mkdir(parents=True, exist_ok=True)
                raw_path.write_text(raw_text, encoding="utf-8")
                logical = f"classes/{cid}/raw_log.md"
                readonly_files[logical] = raw_path
                mounted_for_class.append(
                    f"  - `{logical}`（完整原始转写/板书记录，{len(raw_text)} 字）"
                )

            if mounted_for_class:
                class_manifest_lines.append(f"- **{title}**（课次 ID：`{cid}`，日期：{cls_date}）")
                class_manifest_lines.extend(mounted_for_class)
            else:
                skipped_classes.append(cid)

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
            orig_name = str(mat.get("name") or mat.get("filename") or mat["id"])
            safe_orig = _safe_filename(orig_name)
            stem = Path(safe_orig).stem.lstrip(".") or str(mat["id"])
            ext_tag = Path(safe_orig).suffix.lstrip(".").lower()
            logical = f"materials/{stem}.md"
            if logical in readonly_files and ext_tag:
                logical = f"materials/{stem}_{ext_tag}.md"
            if logical in readonly_files:
                logical = f"materials/{stem}_{mat['id']}.md"
            readonly_files[logical] = ext_p
            source_tag = "Canvas" if mat.get("source") == "canvas" else "本地上传"
            canvas_path = str(mat.get("canvas_path") or "").strip()
            extra = f"，Canvas 路径：`{canvas_path}`" if canvas_path else ""
            material_manifest_lines.append(
                f"- `{logical}` — 原文件 `{orig_name}`（来源：{source_tag}{extra}，{len(txt)} 字）"
            )

        if not class_manifest_lines and not material_manifest_lines:
            raise RuntimeError("所有课次与课程资料均无可用内容，无法生成学期复习。")

        date_range_label = _format_date_range_label(start_date, end_date)
        manifest_lines = [
            f"# 课程「{course_name}」学习资料清单",
            "",
            f"- 课程名称：{course_name}",
        ]
        if date_range_label:
            manifest_lines.append(f"- 选定课次日期范围：{date_range_label}")
        manifest_lines.extend(
            [
                f"- 已挂载课次数：{len(class_ids) - len(skipped_classes)}",
                f"- 已挂载课件/资料数：{len(material_manifest_lines)}",
                "",
            ]
        )
        if skipped_classes:
            manifest_lines.append(f"- 缺失材料已跳过课次：{', '.join(skipped_classes)}")
            manifest_lines.append("")
        manifest_lines.append("## 课次源文件（`classes/`）")
        manifest_lines.append("")
        if class_manifest_lines:
            manifest_lines.extend(class_manifest_lines)
        else:
            manifest_lines.append("（无已挂载课次文件）")
        manifest_lines.extend(["", "## 课件与补充资料（`materials/`）", ""])
        if material_manifest_lines:
            manifest_lines.extend(material_manifest_lines)
        else:
            manifest_lines.append("（无已挂载课件或补充资料）")

        manifest_path = ctx.workspace.path("_mounted/sources_manifest.md")
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
        readonly_files["sources_manifest.md"] = manifest_path
        return readonly_files, skipped_classes

    def _run_write(
        self,
        ctx: StepContext,
        course_id: str,
        class_ids: list[str],
        instruction: str | None,
        *,
        course_name: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> None:
        resolved_name = course_name or self._resolve_course_name(ctx.user_id, course_id)
        readonly_files, _skipped = self._mount_workspace_sources(
            ctx,
            course_id,
            class_ids,
            course_name=resolved_name,
            start_date=start_date,
            end_date=end_date,
        )
        readonly = tuple(readonly_files)
        target = ctx.workspace.path("note_semester_review.md")
        if not target.is_file():
            target.write_text(f"# {resolved_name} 学期复习总纲\n\n", encoding="utf-8")
        files = {**readonly_files, "note_semester_review.md": target}

        max_subagents = max(1, int(self.settings.get("notes.max_subagents") or 4))
        review_enabled = bool(self.settings.get("notes.review_enabled"))
        review_cfg = None
        if review_enabled:
            review_cfg = {
                "prompt": (
                    "请先对 note_semester_review.md 调用 check_markdown_render 检查公式与 Markdown 渲染，"
                    "再通过并行抽查约 25 处关键知识点（验证 90% 以上知识点覆盖率，0.1 显著性水平）"
                    "深入核查：定理证明思路与推导是否完整、作业/习题是否含解题思路与解答、是否剔除闲话与元叙述、"
                    "以及是否正确覆盖 sources_manifest.md 列出的全部课次与课件资料．"
                ),
                "role": "semester_review",
                "system": SEMESTER_REVIEW_SYSTEM_PROMPT,
                "maxRounds": int(self.settings.get("notes.review_max_rounds") or 0),
                "targets": ["note_semester_review.md"],
                "sources": list(readonly),
                "assistant": {
                    "role": "semester_assistant",
                    "limit": max_subagents,
                    "system": SEMESTER_REVIEW_ASSISTANT_SYSTEM_PROMPT,
                    "readonly": True,
                    "maxSteps": 30,
                },
            }

        prompt = (
            f"课程「{resolved_name}」的全部课次笔记/原始记录（`classes/...`）与课程课件/资料（`materials/...`）均已完整挂载至当前工作区，清单见 `sources_manifest.md`．\n"
            "请按工作流完成高质量的 `note_semester_review.md`：\n"
            "1. 先读取 `sources_manifest.md`，将各课次与课件文件合理分组，使用 `spawn_subagent` 并行派发多个 `semester_assistant` 子代理全面提取全部知识点，并通过 `wait_subagent` 收集结果；\n"
            "2. 按学科知识体系重组撰稿：写明定理证明思路与完整步骤（缺失处用 `::: fill` 独立补全），作业/习题须给解题思路与完整解答，剔除闲话、轶事、排版版本说明与元叙述，并严格遵守 KaTeX/Markdown 规范；\n"
            "3. 保存 `note_semester_review.md` 后，务必调用 `check_markdown_render(path=\"note_semester_review.md\")` 检查并修复全部渲染错误（`error_count == 0`）．"
        )
        date_range_label = _format_date_range_label(start_date, end_date)
        if date_range_label:
            prompt = (
                f"本次复习范围限定为课次日期 {date_range_label}，请围绕该范围内的课次与资料整理知识体系复习总纲．\n\n"
                + prompt
            )
        if instruction:
            prompt = f"{instruction}\n\n{prompt}"
        if review_cfg:
            prompt += "\n确认 check_markdown_render 通过后调用 request_review，确保审阅通过．"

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
                tools=list(AgentToolName),
                meta={
                    "phase": "semester",
                    "step_id": "write",
                    "assistant": {
                        "role": "semester_assistant",
                        "limit": max_subagents,
                        "system": SEMESTER_ASSISTANT_SYSTEM_PROMPT,
                        "readonly": True,
                        "maxSteps": 45,
                    },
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
        discovered = self._discover_course_classes(
            uid, course_id, None, load_remote=True
        )
        classes = [
            {
                "class_id": str(item.get("class_id") or ""),
                "title": str(item.get("title") or item.get("class_id") or ""),
                "date": _calendar_date_dict(item.get("date")) if isinstance(item.get("date"), date) else None,
            }
            for item in discovered
            if item.get("class_id")
        ]
        input_svc = self.ctx.service("input")
        canvas_sync_available = False
        if input_svc is not None and str(course_id).isdigit():
            with user_context(uid), suppress(Exception):
                canvas_sync_available = bool(input_svc.has_canvas_token())
        return {
            "course_id": course_id,
            "course_name": self._resolve_course_name(uid, course_id),
            "has_published": published.is_file(),
            "phase": phase.model_dump() if phase else None,
            "materials": self._read_manifest(uid, course_id)
            if self.ctx.can("semester.material.read")
            else [],
            "classes": classes,
            "canvas_sync_available": canvas_sync_available,
        }

    def stop(self, course_id: str) -> dict[str, Any]:
        uid = require_user_id()
        self.ctx.scheduler.cancel_phase(
            Scope(kind="course", id=course_id), "semester", user_id=uid
        )
        return {"ok": True}
