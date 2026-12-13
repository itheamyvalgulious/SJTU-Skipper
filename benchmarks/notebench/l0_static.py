"""L0 deterministic static checker for note format, LaTeX, markers, footnotes, and STC."""

from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from plugins.document_stc.checker import check_file

from .schema import L0Report, NoteTriplet

_AVOID_PATH = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "plugins"
    / "document_stc"
    / "avoid.json"
)
_CODE_FENCE_RE = re.compile(
    r"(^```.*?^```\s*$|^~~~.*?^~~~\s*$|`[^`\n]+`)", re.DOTALL | re.MULTILINE
)
_FORBIDDEN_LATEX_RE = re.compile(r"\\\[|\\\]|\\\(|\\\)")
_FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.+)$", re.MULTILINE)
_FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]]+)\](?!:)")
_MARKER_OPEN_RE = re.compile(r"^[ \t]*:::[ \t]+(fill|extra)[ \t]*$")
_MARKER_CLOSE_RE = re.compile(r"^[ \t]*:::[ \t]*$")


def _strip_code(text: str) -> str:
    return _CODE_FENCE_RE.sub("", text)


def _check_latex(filename: str, text: str, issues: list[str]) -> str:
    """Return the text outside math. Keep line numbers for marker diagnostics."""
    cleaned = _strip_code(text)
    if _FORBIDDEN_LATEX_RE.search(cleaned):
        issues.append(f"{filename}: 使用了禁止的 \\[、\\]、\\( 或 \\) 公式定界符")

    lines = cleaned.splitlines()
    display_start = 0
    for idx, raw in enumerate(lines, 1):
        if raw.strip() == "$$":
            display_start = 0 if display_start else idx
            lines[idx - 1] = ""
        elif display_start:
            if not raw.strip():
                issues.append(
                    f"{filename}:{idx}: 行间公式（始于第 {display_start} 行）内部存在空行"
                )
            lines[idx - 1] = ""
        elif "$" in raw:
            parts = []
            start = 0
            in_math = False
            pos = 0
            while pos < len(raw):
                if raw[pos] == "\\":
                    pos += 2
                    continue
                if raw.startswith("$$", pos):
                    issues.append(f"{filename}:{idx}: 行间公式定界符 $$ 必须单独成行")
                    break
                if raw[pos] == "$":
                    if in_math:
                        start = pos + 1
                    else:
                        parts.append(raw[start:pos] + "$")
                    in_math = not in_math
                pos += 1
            if in_math:
                issues.append(f"{filename}:{idx}: 行内公式 $ 定界符未闭合配对")
            else:
                lines[idx - 1] = "".join(parts) + raw[start:]
    if display_start:
        issues.append(f"{filename}:{display_start}: 行间公式 $$ 未闭合")
    return "\n".join(lines)


def _check_markers(filename: str, cleaned: str, *, supplement_level: str) -> list[str]:
    issues: list[str] = []

    # Check inline {+ ... +} pairing and non-nesting
    pos = 0
    depth = 0
    while pos < len(cleaned):
        if cleaned.startswith("{+", pos):
            depth += 1
            if depth > 1:
                issues.append(f"{filename}: 行内补充标记 {{+…+}} 出现嵌套")
                break
            open_pos = pos
            pos += 2
        elif cleaned.startswith("+}", pos):
            if depth == 0:
                issues.append(f"{filename}: 出现未配对的闭合标记 +}}")
                break
            if not cleaned[open_pos + 2 : pos].strip():
                issues.append(f"{filename}: 行内补充标记 {{+…+}} 内容为空")
            depth -= 1
            pos += 2
        else:
            pos += 1
    if depth != 0:
        issues.append(f"{filename}: 行内补充标记 {{+ 未闭合")

    # Check ::: fill / ::: extra block pairing, non-nesting, and supplement_level
    active_block: str | None = None
    for idx, line in enumerate(cleaned.splitlines(), 1):
        m_open = _MARKER_OPEN_RE.match(line)
        m_close = _MARKER_CLOSE_RE.match(line)
        if m_open:
            kind = m_open.group(1)
            if active_block is not None:
                issues.append(
                    f"{filename}:{idx}: 块级补充标记 ::: {kind} 嵌套在 ::: {active_block} 内"
                )
            active_block = kind
            if kind == "extra" and supplement_level == "none":
                issues.append(
                    f"{filename}:{idx}: 课外补充范围为 none 时禁止输出 ::: extra 块"
                )
        elif m_close and not m_open:
            if active_block is None:
                issues.append(f"{filename}:{idx}: 出现多余的闭合标记 :::")
            else:
                active_block = None
    if active_block is not None:
        issues.append(f"{filename}: 块级标记 ::: {active_block} 未闭合")
    return issues


def _check_footnotes(filename: str, text: str) -> list[str]:
    cleaned = _strip_code(text)
    issues: list[str] = []
    defs = {m.group(1): m.group(2).strip() for m in _FOOTNOTE_DEF_RE.finditer(cleaned)}
    # Strip definition lines before finding body references
    body_only = _FOOTNOTE_DEF_RE.sub("", cleaned)
    refs = set(_FOOTNOTE_REF_RE.findall(body_only))

    for missing_def in sorted(refs - set(defs)):
        issues.append(f"{filename}: 正文引用了未定义的脚注 [^{missing_def}]")
    for orphan_def in sorted(set(defs) - refs):
        issues.append(f"{filename}: 定义了未被正文引用的孤立脚注 [^{orphan_def}]")
    for fn_id in sorted(set(defs) | refs):
        if fn_id.isdigit():
            issues.append(
                f"{filename}: 脚注标识 [^{fn_id}] 使用了纯数字顺序编号（须使用英文语义词组）"
            )
    return issues


def evaluate_l0(
    notes: NoteTriplet,
    *,
    supplement_level: str = "none",
    avoid_entries: list | None = None,
) -> L0Report:
    """Run deterministic static verification across all three note files."""
    avoid = (
        avoid_entries
        if avoid_entries is not None
        else json.loads(_AVOID_PATH.read_text(encoding="utf-8"))
    )
    violations: list[str] = []
    stc_errors = 0
    stc_warnings = 0

    if not any(
        line.strip() and not line.lstrip().startswith("#")
        for line in notes.knowledge.splitlines()
    ):
        violations.append("note_knowledge.md: 知识笔记正文为空")

    with TemporaryDirectory(prefix="notebench-l0-") as root:
        tmp = Path(root)
        for name, content in notes.files().items():
            file_path = tmp / name
            file_path.write_text(content, encoding="utf-8")
            stc = check_file(file_path, name=name, avoid=avoid)
            stc_errors += int(stc["errors"])
            stc_warnings += int(stc["warnings"])
            for item in stc["issues"]:
                if item["level"] == "error":
                    violations.append(
                        f"{name}:{item['line']}: STC {item['rule']} {item['reason']} ({item['match']})"
                    )
            prose = _check_latex(name, content, violations)
            violations.extend(
                _check_markers(name, prose, supplement_level=supplement_level)
            )
            violations.extend(_check_footnotes(name, content))

    # Structural violations deduct 0.15 each, STC errors deduct 0.04 each
    structural_count = len(violations) - stc_errors
    penalty = 0.15 * max(0, structural_count) + 0.04 * stc_errors + 0.005 * stc_warnings
    score = max(0.0, min(1.0, round(1.0 - penalty, 4)))
    passed = structural_count == 0 and stc_errors == 0
    return L0Report(
        passed=passed,
        score=score,
        stc_errors=stc_errors,
        stc_warnings=stc_warnings,
        violations=tuple(violations),
    )
