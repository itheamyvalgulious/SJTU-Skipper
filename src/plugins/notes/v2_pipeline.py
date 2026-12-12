"""7-step structured note generation & proactive supplementation pipeline helpers.

Pipeline stages:
    1. ``source``     -> merge transcript & visual streams, emit ``source_meta.json``
    2. ``outline``    -> 4-category block outline (``theorem``, ``remark``, ``proof``, ``example``)
    3. ``draft``      -> faithful draft following ``outline.json`` without premature markers
    4. ``assess``     -> parallel sliding-window assessment with ``-3..+3`` block overlap & learning mastery
    5. ``supplement`` -> parallel ``fill`` / ``extra`` writing with ``-3..+3`` overlap & deterministic assembly
    6. ``review``     -> whole-note accuracy, trigger validity, non-duplication & marker syntax review
    7. ``edit``       -> single-round targeted edit when ``review`` fails (skipped when ``review`` passes)
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .prompts import NOTE_HEADERS, SupplementLevel

BLOCK_KINDS: tuple[str, ...] = ("theorem", "remark", "proof", "example")
EXTRA_CATEGORIES: tuple[str, ...] = ("counterexample", "intuition", "simpler_proof")
ALL_SUPPLEMENT_CATEGORIES: tuple[str, ...] = ("missing_step", *EXTRA_CATEGORIES)

CATEGORY_LABELS: dict[str, str] = {
    "missing_step": "步骤补全",
    "counterexample": "反例",
    "intuition": "直观解释",
    "simpler_proof": "更简证明",
}

PIPELINE_STEP_DEFS: tuple[tuple[str, str], ...] = (
    ("source", "原始记录"),
    ("outline", "四分类大纲"),
    ("draft", "忠实初稿"),
    ("assess", "补充评估"),
    ("supplement", "补充写作"),
    ("review", "全文审阅"),
    ("edit", "定点修订"),
)

_BLOCK_COMMENT_RE = re.compile(
    r"<!--\s*skipper:block\s+id=\"(?P<id>[A-Za-z0-9_-]+)\"(?:\s+kind=\"(?P<kind>[a-z_]+)\")?\s*-->"
    r"(?P<body>[\s\S]*?)"
    r"<!--\s*/skipper:block\s*-->",
    re.MULTILINE,
)
_STRIP_BLOCK_TAGS_RE = re.compile(
    r"^\s*<!--\s*/?skipper:block[^>]*-->\s*\n?", re.MULTILINE
)
_PREMATURE_FENCE_RE = re.compile(
    r"^:::[ \t]*(?:fill|extra)(?:[ \t]+[^\n]*)?\n([\s\S]*?)^:::[ \t]*\n?",
    re.MULTILINE,
)
_PREMATURE_INLINE_FILL_RE = re.compile(r"\{\+([\s\S]*?)\+\}")


def initial_pipeline_nodes() -> list[dict[str, Any]]:
    return [
        {
            "id": step_id,
            "label": label,
            "state": "pending",
            "completed": None,
            "total": None,
            "summary": "",
        }
        for step_id, label in PIPELINE_STEP_DEFS
    ]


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
        try:
            return json.loads(cleaned)
        except ValueError:
            pass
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


def _coerce_block_kind(raw_kind: Any) -> str:
    val = str(raw_kind or "").strip().lower()
    if val in BLOCK_KINDS:
        return val
    if any(k in val for k in ("proof", "证", "推导")):
        return "proof"
    if any(k in val for k in ("example", "例", "题", "应用")):
        return "example"
    if any(k in val for k in ("remark", "注", "评", "背景", "动机")):
        return "remark"
    return "theorem"


def normalize_outline(raw_payload: Any, lecture_source: str) -> dict[str, Any]:
    """Validate and normalize a 4-category block outline, with deterministic fallback."""
    raw_blocks: list[Any] = []
    gossip_items: list[str] = []
    notice_items: list[str] = []
    if isinstance(raw_payload, Mapping):
        if isinstance(raw_payload.get("blocks"), list):
            raw_blocks = list(raw_payload["blocks"])
        gossip_items = [
            str(x).strip()
            for x in (raw_payload.get("gossip") or raw_payload.get("gossip_items") or ())
            if str(x).strip()
        ]
        notice_items = [
            str(x).strip()
            for x in (raw_payload.get("notices") or raw_payload.get("notice_items") or ())
            if str(x).strip()
        ]
    elif isinstance(raw_payload, list):
        raw_blocks = list(raw_payload)

    blocks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_blocks, start=1):
        if not isinstance(item, Mapping):
            continue
        raw_id = re.sub(r"[^A-Za-z0-9_-]", "", str(item.get("block_id") or item.get("id") or ""))
        bid = raw_id if raw_id and raw_id not in seen_ids else f"b{idx:02d}"
        seen_ids.add(bid)
        kind = _coerce_block_kind(item.get("kind"))
        section = str(item.get("section") or "核心知识").strip().lstrip("#").strip() or "核心知识"
        title = str(item.get("title") or f"{section}（{idx}）").strip().lstrip("#").strip()
        span = str(item.get("span") or item.get("time_span") or "").strip()
        summary = str(item.get("summary") or item.get("points") or title).strip()
        blocks.append(
            {
                "block_id": bid,
                "kind": kind,
                "section": section,
                "title": title,
                "span": span,
                "summary": summary,
            }
        )

    if not blocks:
        # Deterministic fallback partition from lecture_source lines so pipeline never breaks
        lines = [ln.strip() for ln in lecture_source.splitlines() if ln.strip()]
        chunk_size = max(1, min(12, max(1, len(lines) // 3 or 1)))
        for idx, offset in enumerate(range(0, max(1, len(lines)), chunk_size), start=1):
            snippet = " ".join(lines[offset : offset + chunk_size])[:240]
            blocks.append(
                {
                    "block_id": f"b{idx:02d}",
                    "kind": BLOCK_KINDS[(idx - 1) % len(BLOCK_KINDS)],
                    "section": "课堂核心内容",
                    "title": f"知识单元 {idx}",
                    "span": f"lines {offset + 1}-{min(len(lines), offset + chunk_size)}",
                    "summary": snippet or "课堂核心内容整理",
                }
            )
            if len(blocks) >= 12:
                break

    return {
        "blocks": blocks,
        "gossip_items": gossip_items,
        "notice_items": notice_items,
    }


def render_outline_markdown(outline: Mapping[str, Any]) -> str:
    lines = ["# 课堂笔记四分类大纲", ""]
    current_sec = None
    for blk in outline.get("blocks") or ():
        sec = blk["section"]
        if sec != current_sec:
            current_sec = sec
            lines.append(f"## {sec}")
            lines.append("")
        span_part = f"（来源范围：{blk['span']}）" if blk.get("span") else ""
        lines.append(
            f"- **`{blk['block_id']}` [{blk['kind']}] {blk['title']}**{span_part}：{blk['summary']}"
        )
    if outline.get("gossip_items"):
        lines.extend(["", "## 闲话与分享线索", ""])
        for item in outline["gossip_items"]:
            lines.append(f"- {item}")
    if outline.get("notice_items"):
        lines.extend(["", "## 课程通知线索", ""])
        for item in outline["notice_items"]:
            lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def strip_premature_supplement_markers(markdown: str) -> str:
    """Ensure Step 3 (`draft`) remains strictly faithful without `{+…+}` / `::: fill` / `::: extra`."""
    cleaned = _PREMATURE_FENCE_RE.sub(lambda m: m.group(1), markdown)
    cleaned = _PREMATURE_INLINE_FILL_RE.sub(lambda m: m.group(1), cleaned)
    return cleaned


def strip_internal_block_comments(markdown: str) -> str:
    return _STRIP_BLOCK_TAGS_RE.sub("", markdown)


def parse_draft_blocks(
    draft_md: str, outline: Mapping[str, Any]
) -> tuple[str, list[dict[str, Any]], str]:
    """Split `draft_knowledge.md` into `(preamble, blocks, epilogue_footnotes)`."""
    outline_blocks = list(outline.get("blocks") or ())
    outline_by_id = {b["block_id"]: b for b in outline_blocks}

    # Separate trailing footnote definitions (`[^id]: ...`) so supplements never land below footnotes
    fn_match = re.search(r"\n(?=\[\^[^\]]+\]:)", draft_md)
    if fn_match:
        main_body = draft_md[: fn_match.start()].rstrip()
        epilogue = draft_md[fn_match.start() :].lstrip("\n")
    else:
        main_body = draft_md.rstrip()
        epilogue = ""

    matches = list(_BLOCK_COMMENT_RE.finditer(main_body))
    if matches:
        preamble = strip_internal_block_comments(main_body[: matches[0].start()]).strip()
        if not preamble:
            preamble = NOTE_HEADERS["note_knowledge.md"].strip()
        parsed_blocks: list[dict[str, Any]] = []
        for idx, m in enumerate(matches):
            bid = m.group("id")
            meta = outline_by_id.get(bid, {})
            kind = _coerce_block_kind(m.group("kind") or meta.get("kind"))
            body = strip_internal_block_comments(m.group("body")).strip()
            # Capture any unlabelled inter-block text right after this block before next block tag
            next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(main_body)
            trailing = strip_internal_block_comments(main_body[m.end() : next_start]).strip()
            if trailing:
                body = f"{body}\n\n{trailing}" if body else trailing
            parsed_blocks.append(
                {
                    "block_id": bid,
                    "kind": kind,
                    "title": str(meta.get("title") or bid),
                    "section": str(meta.get("section") or ""),
                    "text": body,
                }
            )
        return preamble, parsed_blocks, epilogue

    # Fallback: split by ### or ## headings when writer omitted HTML block tags
    clean_main = strip_internal_block_comments(main_body)
    lines = clean_main.splitlines()
    title_line = NOTE_HEADERS["note_knowledge.md"].strip()
    body_lines = lines
    if lines and lines[0].startswith("# "):
        title_line = lines[0].strip()
        body_lines = lines[1:]

    sections: list[list[str]] = []
    current: list[str] = []
    for ln in body_lines:
        if (ln.startswith("### ") or ln.startswith("## ")) and any(
            x.strip() for x in current
        ):
            sections.append(current)
            current = [ln]
        else:
            current.append(ln)
    if any(x.strip() for x in current):
        sections.append(current)

    if not sections:
        sections = [body_lines]

    fallback_blocks: list[dict[str, Any]] = []
    for idx, sec_lines in enumerate(sections):
        meta = outline_blocks[idx] if idx < len(outline_blocks) else {}
        bid = str(meta.get("block_id") or f"b{idx + 1:02d}")
        kind = _coerce_block_kind(meta.get("kind") or BLOCK_KINDS[idx % len(BLOCK_KINDS)])
        heading = next(
            (ln.lstrip("#").strip() for ln in sec_lines if ln.startswith("#")),
            str(meta.get("title") or f"段落 {idx + 1}"),
        )
        fallback_blocks.append(
            {
                "block_id": bid,
                "kind": kind,
                "title": heading,
                "section": str(meta.get("section") or ""),
                "text": "\n".join(sec_lines).strip(),
            }
        )
    return title_line, fallback_blocks, epilogue


def build_assess_windows(
    blocks: Sequence[Mapping[str, Any]],
    window_size: int = 4,
    overlap: int = 3,
) -> list[dict[str, Any]]:
    """Build sliding windows of *window_size* blocks with `-overlap..+overlap` read-only context."""
    step = max(1, int(window_size))
    ov = max(0, int(overlap))
    total = len(blocks)
    windows: list[dict[str, Any]] = []
    for w_idx, start in enumerate(range(0, total, step)):
        end = min(total, start + step)
        before = list(blocks[max(0, start - ov) : start])
        targets = list(blocks[start:end])
        after = list(blocks[end : min(total, end + ov)])
        windows.append(
            {
                "window_index": w_idx,
                "before": before,
                "targets": targets,
                "after": after,
                "target_ids": {b["block_id"] for b in targets},
            }
        )
    return windows


def block_overlap_context(
    blocks: Sequence[Mapping[str, Any]],
    target_block_id: str,
    overlap: int = 3,
) -> tuple[list[Mapping[str, Any]], Mapping[str, Any] | None, list[Mapping[str, Any]]]:
    """Return `(preceding_3, target_block, following_3)` for a single supplement item."""
    ov = max(0, int(overlap))
    for idx, blk in enumerate(blocks):
        if blk["block_id"] == target_block_id:
            before = list(blocks[max(0, idx - ov) : idx])
            after = list(blocks[idx + 1 : min(len(blocks), idx + 1 + ov)])
            return before, blk, after
    return [], None, []


def query_learning_mastery_for_blocks(
    learning_service: Any, blocks: Sequence[Mapping[str, Any]]
) -> str:
    """Query user's learning store in Python to pre-inject proficiency hints into `supplement_assess`."""
    if learning_service is None:
        return "（无已记录学情，按标准课程难度评估）"
    keywords = [
        str(b.get("title") or "").strip()
        for b in blocks
        if str(b.get("title") or "").strip()
    ]
    query = " ".join(keywords)[:300]
    if not query:
        return "（无已记录学情，按标准课程难度评估）"
    try:
        records = learning_service.search(query, keywords=keywords[:6], limit=5)
    except Exception:
        return "（无已记录学情，按标准课程难度评估）"
    if not records:
        return "（未检索到相关历史学情记录，按标准课程难度评估）"
    lines = []
    for rec in records:
        topic = rec.get("topic") or ""
        level = rec.get("level") or ""
        evidence = rec.get("evidence") or ""
        lines.append(f"- {topic}：掌握度 `{level}`（依据：{evidence}）")
    return "\n".join(lines)


def normalize_assessment_items(
    raw_payload: Any,
    *,
    allowed_block_ids: set[str],
    supplement_level: str,
    id_prefix: str = "sup",
) -> list[dict[str, Any]]:
    """Validate and filter assessment items for a window."""
    items_raw: list[Any] = []
    if isinstance(raw_payload, Mapping):
        if isinstance(raw_payload.get("items"), list):
            items_raw = list(raw_payload["items"])
        elif isinstance(raw_payload.get("supplements"), list):
            items_raw = list(raw_payload["supplements"])
    elif isinstance(raw_payload, list):
        items_raw = list(raw_payload)

    allow_extra = supplement_level != SupplementLevel.NONE
    max_per_window = 4 if supplement_level == SupplementLevel.FULL else 2
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(items_raw, start=1):
        if not isinstance(item, Mapping):
            continue
        bid = str(item.get("block_id") or "").strip()
        if bid not in allowed_block_ids:
            continue
        kind = str(item.get("kind") or "fill").strip().lower()
        if kind not in {"fill", "extra"}:
            kind = "fill"
        if kind == "extra" and not allow_extra:
            continue
        raw_cat = str(item.get("category") or "").strip().lower()
        if kind == "fill":
            category = "missing_step"
        else:
            category = raw_cat if raw_cat in EXTRA_CATEGORIES else "intuition"
        instruction = str(item.get("instruction") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if not instruction:
            continue
        normalized.append(
            {
                "item_id": f"{id_prefix}_{idx:02d}",
                "block_id": bid,
                "anchor": str(item.get("anchor") or "").strip(),
                "kind": kind,
                "category": category,
                "title": str(item.get("title") or CATEGORY_LABELS[category]).strip(),
                "reason": reason or "补齐推导衔接或深化理解",
                "instruction": instruction,
            }
        )
        if len(normalized) >= max_per_window:
            break
    return normalized


def format_supplement_snippet(item: Mapping[str, Any], raw_output: str) -> dict[str, Any]:
    """Normalize a single `supplement_write` output into deterministic block or inline insertion."""
    payload = extract_json_payload(raw_output)
    mode = "block"
    anchor = str(item.get("anchor") or "").strip()
    content = (raw_output or "").strip()
    title = str(item.get("title") or CATEGORY_LABELS.get(str(item.get("category")), "补充")).strip()

    if isinstance(payload, Mapping) and payload.get("content"):
        content = str(payload.get("content") or "").strip()
        mode = str(payload.get("mode") or "block").strip().lower()
        if payload.get("anchor"):
            anchor = str(payload["anchor"]).strip()
        if payload.get("title"):
            title = str(payload["title"]).strip()

    # Strip outer ::: fences if model already wrapped content so we wrap deterministically once
    content = _PREMATURE_FENCE_RE.sub(lambda m: m.group(1), content).strip()
    content = _PREMATURE_INLINE_FILL_RE.sub(lambda m: m.group(1), content).strip()
    if not content:
        return {"item_id": item["item_id"], "block_id": item["block_id"], "empty": True}

    kind = str(item.get("kind") or "fill")
    category = str(item.get("category") or "missing_step")
    if kind == "fill" and mode == "inline" and "\n" not in content and len(content) <= 120:
        rendered = f"{{+{content}+}}"
        return {
            "item_id": item["item_id"],
            "block_id": item["block_id"],
            "mode": "inline",
            "anchor": anchor,
            "rendered": rendered,
            "empty": False,
        }

    if kind == "fill":
        rendered = f"::: fill\n{content}\n:::"
    else:
        cat_label = CATEGORY_LABELS.get(category, "课外延伸")
        clean_title = title if title.startswith(cat_label) else f"{cat_label}：{title}"
        rendered = f"::: extra {clean_title}\n{content}\n:::"
    return {
        "item_id": item["item_id"],
        "block_id": item["block_id"],
        "mode": "block",
        "anchor": anchor,
        "rendered": rendered,
        "empty": False,
    }


def check_marker_syntax(markdown: str) -> list[str]:
    """Verify paired, non-nested `{+…+}` and `::: fill` / `::: extra` containers."""
    issues: list[str] = []
    in_code_fence = ""
    in_supplement_container = False
    open_line = 0

    for lineno, line in enumerate(markdown.splitlines(), start=1):
        code_m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if code_m:
            marker = code_m.group(1)
            if not in_code_fence:
                in_code_fence = marker
            elif marker[0] == in_code_fence[0] and len(marker) >= len(in_code_fence):
                in_code_fence = ""
            continue
        if in_code_fence:
            continue

        stripped = line.strip()
        if re.match(r"^:::[ \t]*(?:fill|extra)(?:[ \t]+.*)?$", stripped):
            if in_supplement_container:
                issues.append(
                    f"第 {lineno} 行出现嵌套的 `:::` 补充容器（上一容器始于第 {open_line} 行）"
                )
            in_supplement_container = True
            open_line = lineno
        elif stripped == ":::":
            if not in_supplement_container:
                issues.append(f"第 {lineno} 行出现未配对的闭合 `:::`")
            in_supplement_container = False

    if in_supplement_container:
        issues.append(f"第 {open_line} 行开启的 `:::` 补充容器缺少闭合 `:::`")

    # Check inline {+ ... +} pairing outside code fences
    scrubbed = re.sub(r"```[\s\S]*?```", "", markdown)
    depth = 0
    i = 0
    while i < len(scrubbed):
        if scrubbed.startswith("{+", i):
            depth += 1
            if depth > 1:
                issues.append("存在嵌套的行内 `{+…+}` 补充标记")
                break
            i += 2
            continue
        if scrubbed.startswith("+}", i):
            depth -= 1
            if depth < 0:
                issues.append("存在未配对的闭合 `+}` 补充标记")
                break
            i += 2
            continue
        i += 1
    if depth > 0:
        issues.append("存在未闭合的行内 `{+` 补充标记")
    return issues


def repair_marker_syntax(markdown: str) -> str:
    """Auto-close any dangling `:::` container or `{+` inline marker as a deterministic safety net."""
    lines_out: list[str] = []
    in_container = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if re.match(r"^:::[ \t]*(?:fill|extra)(?:[ \t]+.*)?$", stripped):
            if in_container:
                lines_out.append(":::")
            in_container = True
            lines_out.append(line)
        elif stripped == ":::":
            if in_container:
                in_container = False
                lines_out.append(":::")
        else:
            lines_out.append(line)
    if in_container:
        lines_out.append(":::")
    result = "\n".join(lines_out)
    if result.count("{+") > result.count("+}"):
        result += "+}" * (result.count("{+") - result.count("+}"))
    if not result.endswith("\n"):
        result += "\n"
    return result


def assemble_supplemented_markdown(
    preamble: str,
    blocks: Sequence[Mapping[str, Any]],
    epilogue: str,
    supplements: Sequence[Mapping[str, Any]],
) -> str:
    """Deterministically weave generated `fill` and `extra` snippets into `blocks`."""
    by_block: dict[str, list[Mapping[str, Any]]] = {}
    for sup in supplements:
        if not sup.get("empty"):
            by_block.setdefault(str(sup["block_id"]), []).append(sup)

    assembled_blocks: list[str] = []
    for blk in blocks:
        text = str(blk.get("text") or "").strip()
        items = by_block.get(str(blk["block_id"]), [])
        trailing_blocks: list[str] = []
        for sup in items:
            anchor = str(sup.get("anchor") or "").strip()
            rendered = str(sup.get("rendered") or "").strip()
            if not rendered:
                continue
            if sup.get("mode") == "inline":
                if anchor and anchor in text:
                    text = text.replace(anchor, f"{anchor}{rendered}", 1)
                else:
                    text = f"{text} {rendered}".strip()
            else:
                if anchor and anchor in text:
                    idx = text.find(anchor)
                    para_end = text.find("\n\n", idx)
                    if para_end == -1:
                        trailing_blocks.append(rendered)
                    else:
                        text = (
                            f"{text[:para_end]}\n\n{rendered}{text[para_end:]}"
                        )
                else:
                    trailing_blocks.append(rendered)
        if trailing_blocks:
            text = "\n\n".join([part for part in (text, *trailing_blocks) if part])
        if text:
            assembled_blocks.append(text)

    parts = [preamble.strip(), *assembled_blocks]
    if epilogue.strip():
        parts.append(epilogue.strip())
    joined = "\n\n".join(p for p in parts if p) + "\n"
    return repair_marker_syntax(strip_internal_block_comments(joined))


def parse_review_report(
    raw_text: str, note_texts: Mapping[str, str]
) -> dict[str, Any]:
    """Parse Step 6 (`review`) JSON output and run deterministic marker syntax validation."""
    payload = extract_json_payload(raw_text)
    issues: list[dict[str, Any]] = []
    passed = True
    summary = "审阅通过"

    if isinstance(payload, Mapping):
        if "passed" in payload:
            passed = bool(payload.get("passed"))
        elif "correct" in payload:
            passed = bool(payload.get("correct"))
        summary = str(
            payload.get("summary") or payload.get("explanation") or summary
        ).strip()
        raw_issues = payload.get("issues")
        if not isinstance(raw_issues, list):
            raw_issues = payload.get("findings") or []
        for item in raw_issues:
            if not isinstance(item, Mapping):
                continue
            sev_raw = item.get("severity", item.get("priority", "P3"))
            if isinstance(sev_raw, int):
                severity = f"P{min(3, max(0, sev_raw))}"
            else:
                s_up = str(sev_raw).strip().upper()
                severity = s_up if s_up in {"P0", "P1", "P2", "P3"} else "P2"
            issues.append(
                {
                    "severity": severity,
                    "file_path": str(item.get("file_path") or "note_knowledge.md"),
                    "location": str(
                        item.get("location")
                        or item.get("line_start")
                        or item.get("title")
                        or ""
                    ),
                    "problem": str(
                        item.get("problem") or item.get("title") or item.get("body") or ""
                    ).strip(),
                    "fix": str(item.get("fix") or item.get("body") or "").strip(),
                }
            )
        blocking = [i for i in issues if i["severity"] in {"P0", "P1", "P2"}]
        if blocking:
            passed = False
        elif "passed" not in payload and "correct" not in payload:
            passed = True

    # Deterministic marker syntax check across all 3 note files
    for fname, content in note_texts.items():
        for syntax_err in check_marker_syntax(content):
            passed = False
            issues.append(
                {
                    "severity": "P2",
                    "file_path": fname,
                    "location": "补充标记语法",
                    "problem": syntax_err,
                    "fix": "修复未闭合或嵌套的 `{+…+}` / `::: fill` / `::: extra` 标记，确保成对且不嵌套。",
                }
            )

    if not passed and summary == "审阅通过":
        summary = f"发现 {len(issues)} 项需定点修订的问题"

    return {
        "passed": passed,
        "summary": summary,
        "issues": issues,
    }


OUTLINE_PROMPT = """请阅读课堂来源记录，将本课知识内容划分为结构化四分类段落大纲，并仅输出 JSON 对象（不要输出多余解释）：

四分类 `kind` 只能取以下四个值之一：
- `"theorem"`：定义、公理、命题、引理、定理、核心公式或算法陈述
- `"remark"`：背景动机、直观说明、性质评注、适用条件讨论与小结
- `"proof"`：定理/命题的证明或完整公式推导过程
- `"example"`：具体例题、应用案例、数值计算或练习解析

JSON 输出格式：
```json
{
  "blocks": [
    {
      "block_id": "b01",
      "kind": "theorem",
      "section": "章节名称",
      "title": "小节或知识点标题",
      "span": "对应来源时间段或范围",
      "summary": "该段落需覆盖的核心定义、条件、公式或步骤要点"
    }
  ],
  "gossip_items": ["若来源有与课程知识无关的闲聊/分享则简列，无则空数组"],
  "notice_items": ["若来源有作业、考试、安排变动等通知则简列，无则空数组"]
}
```"""


DRAFT_PROMPT = """请严格遵循 `outline.json`（及可读版 `outline.md`）中的章节与段落顺序，依据 `lecture_source.md` 撰写三份**忠实初稿**（`note_knowledge.md`、`note_gossip.md`、`note_notice.md`）：

1. 在 `note_knowledge.md` 中，对 `outline.json` 的每个 `block` 按顺序用如下成对注释包裹对应正文，以便后续流水线精确定位：
   `<!-- skipper:block id="b01" kind="theorem" -->`
   （该段完整正文，包含 `## 章节` / `### 小节` 标题、定义、前提、公式或推导）
   `<!-- /skipper:block -->`
2. **本步只写忠实于课堂来源的初稿**：禁止在本步自行插入 `{+…+}`、`::: fill` 或 `::: extra` 补充标记（补充评估与写作由后续专门步骤完成）．
3. 保留来源中的全部变量、数值、前提条件与已讲步骤；对识别笔误可做不改变原意的纠错并在文末用 `[^标识]: 说明` 集中写明脚注．"""


ASSESS_SYSTEM_PROMPT = """你是课堂笔记结构化补充评估专家（角色 `supplement_assess`）．
你的任务是针对给定的**目标段落（TARGET BLOCKS）**，结合前后各最多 3 段只读上下文（`READONLY_CONTEXT_BEFORE` / `READONLY_CONTEXT_AFTER`）与学生学情摘要，判断哪些目标段落真正需要补充，并输出 JSON 数组．

### 两类合法补充
1. `"kind": "fill"`（`"category": "missing_step"`）：
   - 课堂板书或讲授存在明显推导跳步、省略了结论成立不可或缺的前提条件、或例题解答缺少关键中间步骤，不补齐会阻碍理解；或者学情显示学生对该前置知识点处于 `unfamiliar` / `shaky`．
   - 若学情显示学生对该常规方法已达 `proficient`，不要做冗余的基础步骤补全．
2. `"kind": "extra"`（仅当当前课外补充范围允许时启用，`category` 必须取以下三类之一）：
   - `"counterexample"`（反例）：去掉某个关键前提后结论失效的具体反例，帮助理解定理边界；
   - `"intuition"`（直观解释）：几何直观、物理意义或结构动机，帮助建立直觉；
   - `"simpler_proof"`（更简证明）：比课堂原证法更简明或视角互补的替代证明思路．

### 严格防重与边界规则
- **只允许对 `TARGET BLOCKS` 中的 `block_id` 产出补充项**；前后只读上下文仅供核查后文是否已经讲过相同结论、反例或证明——凡前后文已有覆盖的内容，严禁重复补充！
- 宁缺毋滥：若目标段落本身推导完整且无需延伸，返回空数组 `{"items": []}`．

只输出如下 JSON：
```json
{
  "items": [
    {
      "block_id": "b02",
      "anchor": "目标段落中紧邻插入点的一小段原文短语（可为空字符串表示段末补充）",
      "kind": "fill",
      "category": "missing_step",
      "title": "简短标题",
      "reason": "触发补充的具体原因及与前后文不重复的依据",
      "instruction": "给补充写作者的具体写作指令（说明需推导的公式、反例构造或直观要点）"
    }
  ]
}
```"""


SUPPLEMENT_WRITE_SYSTEM_PROMPT = """你是课堂笔记定点补充写作者（角色 `supplement_write`）．
你将收到一条经过审核的补充任务（`fill` 或 `extra`）、目标段落原文、以及前后各最多 3 段只读上下文．
请严格遵循以下规则写出补充正文（只输出 JSON）：

1. 绝对不要重复目标段落或前后 3 段上下文中已经写出的定义、公式、反例或解释；符号体系必须与上下文完全一致．
2. 行内公式用 `$...$`，行间公式用独立成行的 `$$`（内部不留空行），不要在输出中自行包裹外层 `::: fill` 或 `::: extra`（外层容器由系统确定性组装）．
3. 若 `kind == "fill"` 且只需在某句内补入不超过一句的简短条件/说明，设 `"mode": "inline"`；若需要完整段落、多步推导或行间公式，设 `"mode": "block"`．`kind == "extra"` 一律设 `"mode": "block"`．

只输出如下 JSON：
```json
{
  "mode": "block",
  "title": "补充小标题",
  "anchor": "原文定位短语（段末插入则留空）",
  "content": "补充的 Markdown 正文（不含外层 ::: 定界符）"
}
```"""


V2_REVIEW_SYSTEM_PROMPT = """你是 7 步笔记管线的全文终审专家（角色 `note_review`），只读核对 `lecture_source.md` 与已完成补充组装的三份笔记（`note_knowledge.md`、`note_gossip.md`、`note_notice.md`）．

请重点检查以下四项：
1. **事实与数学准确性**：定义前提、定理结论、公式推导、例题计算与课程通知是否准确，是否与 `lecture_source.md` 一致．
2. **补充触发合理性**：文中的 `{+…+}`、`::: fill` 与 `::: extra` 内容是否正确、必要，是否存在无依据臆造或错误反例．
3. **上下文防重**：补充块是否与相邻正文或后文段落重复．
4. **标记与公式语法**：`{+…+}`、`::: fill ... :::`、`::: extra ... :::` 及 `$...$` / `$$...$$` 是否严格配对且无嵌套．

严重度分级：
- `P0` / `P1` / `P2` 为阻断性问题（任一存在则 `"passed": false`，交由下一步 `edit` 单轮定点修订）；
- 仅存在 `P3` 细微润色建议或无问题时，必须设 `"passed": true`（此时系统将直接跳过 `edit` 步骤交付成稿）．

只输出如下 JSON：
```json
{
  "passed": true,
  "summary": "1-2 句审阅总结",
  "issues": [
    {
      "severity": "P1",
      "file_path": "note_knowledge.md",
      "location": "章节或段落位置",
      "problem": "具体问题与影响",
      "fix": "明确可执行的定点修改指令"
    }
  ]
}
```"""


EDIT_PROMPT_TEMPLATE = """全文审阅（`review`）未通过，请严格按照 `review_report.json` 中列出的阻断性问题（P0/P1/P2），对 `note_knowledge.md`、`note_gossip.md`、`note_notice.md` 进行**单轮定点修改**：

1. 只修改审阅报告指出的错误、重复或语法损坏位置，保留其余已审阅通过的正确章节与合法 `{+…+}` / `::: fill` / `::: extra` 标记．
2. 确保所有 `{+…+}` 与 `::: fill` / `::: extra` 严格成对闭合且不嵌套，数学公式定界符完整．
3. 直接用 `edit` 或 `write` 保存修正后的文件，完成后简要说明已修复的条目．

审阅问题清单：
{issues_json}
"""
