"""Markdown & KaTeX render validation tool and review completion hook."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / "agent_runtime" / "markdown_check.ts"
)
_FENCE_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _find_bun() -> str:
    found = shutil.which("bun")
    if found:
        return found
    candidates = [
        Path.home() / ".bun" / "bin" / "bun",
        Path("/home/ithea/.bun/bin/bun"),
        *sorted(Path("/home/ithea/.nvm/versions/node").glob("*/bin/bun"), reverse=True),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise RuntimeError("未找到 bun 可执行文件，无法执行 Markdown 渲染检查")


def check_markdown_file(path: Path, *, name: str | None = None) -> dict[str, Any]:
    """Validate KaTeX math and Markdown formatting on a file via Bun + marked + katex."""
    logical_name = name or path.name
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在：{logical_name}")
    # Verify readable UTF-8 up front so binary/corrupt files surface cleanly.
    path.read_text(encoding="utf-8")
    bun = _find_bun()
    proc = subprocess.run(
        [bun, str(_SCRIPT_PATH), str(path), logical_name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"Markdown 渲染检查进程失败（exit={proc.returncode}）：{detail}")
    try:
        report = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Markdown 渲染检查返回无效 JSON：{exc}") from exc
    if not isinstance(report, dict):
        raise RuntimeError("Markdown 渲染检查返回格式错误")
    return report


def check_markdown_render_tool(context: dict[str, Any]) -> dict[str, Any]:
    """Agent extension tool handler for read-only Markdown/KaTeX render validation."""
    name = context.get("parameters", {}).get("path")
    workspace = context.get("workspace") or {}
    if not isinstance(name, str) or name not in workspace:
        report: dict[str, Any] = {
            "error": "文件未获授权．path 必须是工作区逻辑文件名．"
        }
    else:
        try:
            report = check_markdown_file(Path(workspace[name]), name=name)
        except (OSError, UnicodeError):
            report = {
                "file": name,
                "error": "无法读取 UTF-8 文件．检查文件是否存在及其编码．",
            }
        except RuntimeError as exc:
            report = {"file": name, "error": str(exc)}

    has_error = "error" in report
    return {
        "content": [{"type": "text", "text": json.dumps(report, ensure_ascii=False)}],
        "details": (
            {}
            if has_error
            else {
                "file": name,
                "ok": bool(report.get("ok")),
                "error_count": int(report.get("error_count") or 0),
            }
        ),
        "isError": has_error,
    }


def _extract_review_correct(text: str) -> bool | None:
    trimmed = text.strip()
    if not trimmed:
        return None
    candidates: list[str] = [trimmed]
    for match in reversed(_FENCE_JSON_RE.findall(trimmed)):
        block = match.strip()
        if block:
            candidates.append(block)
    start = trimmed.find("{")
    end = trimmed.rfind("}")
    if 0 <= start < end:
        candidates.append(trimmed[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("correct"), bool):
            return parsed["correct"]
    return None


def require_render_check(context: dict[str, Any]) -> dict[str, str] | None:
    """Ensure `semester_review` ran `check_markdown_render` and does not approve broken output."""
    targets = sorted(
        {
            str(item)
            for item in (context.get("review_targets") or ())
            if isinstance(item, str) and item
        }
    )
    if not targets:
        return None

    checked: dict[str, dict[str, Any]] = {}
    for call in context.get("tool_calls") or ():
        if call.get("name") != "check_markdown_render":
            continue
        result = call.get("result")
        if not isinstance(result, dict) or result.get("isError"):
            continue
        details = result.get("details")
        if isinstance(details, dict):
            file_name = details.get("file")
            if isinstance(file_name, str) and file_name:
                checked[file_name] = details

    pending = [name for name in targets if name not in checked]
    if pending:
        paths = "、".join(pending)
        return {
            "continue": f"提交审阅报告前，必须先调用 check_markdown_render 检查以下受审文件：{paths}．"
        }

    broken = [
        f"{name}（{int(checked[name].get('error_count') or 0)} 处渲染错误）"
        for name in targets
        if int(checked[name].get("error_count") or 0) > 0
    ]
    if broken and _extract_review_correct(str(context.get("text") or "")) is True:
        summary = "、".join(broken)
        return {
            "continue": (
                f"check_markdown_render 检测到以下受审文件存在 Markdown/数学公式渲染错误（{summary}）；"
                "存在渲染失败时不得判 correct=true，请把这些错误写入 findings 并令 correct=false．"
            )
        }
    return None
