"""Generate one approved scene. Only the sandbox renderer executes model code."""

import ast
import hashlib
import json
import subprocess
from collections.abc import Callable
from concurrent.futures import CancelledError
from pathlib import Path

from core.scheduler import StepOutcome
from core.workspace import FileWorkspace

from ..log import activity, cache, record, report
from . import contracts
from .compose import section_cues
from .layout import check_setup
from .render import render_scene
from .storage import digest, read, write


def scene_workspace(directory: Path, scene: dict, context: dict) -> FileWorkspace:
    readonly = {
        "brief.md": "\n\n".join(
            [
                scene["markdown"],
                *context["neighbors"],
                json.dumps(context["environment_info"], ensure_ascii=False),
                context["layout"],
            ]
        ),
        "outline.md": context["notation_context"],
        "source.md": context["relevant_source"],
    }
    for name, content in readonly.items():
        write(directory / name, content)
    if not (directory / "scene.py").exists():
        write(directory / "scene.py", "")
    if not (directory / "timing.md").exists():
        body = dict(contracts.blocks(scene["markdown"], 3))["Sections"]
        write(
            directory / "timing.md",
            f"Duration: {scene['duration']}\n### Sections\n{body}",
        )
    return FileWorkspace(
        {name: directory / name for name in (*readonly, "scene.py", "timing.md")},
        readonly=readonly,
    )


def code_error_details(error):
    if isinstance(error, SyntaxError):
        line = (error.text or "").rstrip()
        caret = " " * max(0, (error.offset or 1) - 1) + "^"
        return f"{type(error).__name__}: {error.msg}; line {error.lineno}, column {error.offset}\n{line}\n{caret}"
    return f"{type(error).__name__}: {error}"


def check_code(code, section_ids):
    tree = ast.parse(code)
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    if (
        len(classes) != 1
        or classes[0].name != "GeneratedScene"
        or not any(
            isinstance(b, ast.Name) and b.id == "Scene" for b in classes[0].bases
        )
    ):
        raise ValueError("Expected one GeneratedScene(Scene)")
    forbidden = {
        "open",
        "eval",
        "exec",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "globals",
        "locals",
        "input",
        "breakpoint",
    }
    helpers = {
        n.name
        for n in classes[0].body
        if isinstance(n, ast.FunctionDef)
        and n.name.startswith("_")
        and not n.name.startswith("__")
    }
    cues = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any(alias.name == "*" for alias in node.names):
                raise ValueError("Import each required name explicitly")
            modules = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
            )
            if any(
                m not in ("manim", "math", "numpy", "lecture_layout") for m in modules
            ):
                raise ValueError("Unsupported import")
        if isinstance(node, ast.Name) and node.id in forbidden:
            raise ValueError("Forbidden builtin")
        if isinstance(node, ast.Attribute) and (
            node.attr.startswith("_")
            or node.attr
            in {
                "save",
                "load",
                "loadtxt",
                "savetxt",
                "tofile",
                "fromfile",
                "system",
                "popen",
            }
        ):
            local_helper = (
                isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and node.attr in helpers
            )
            if not local_helper:
                raise ValueError(
                    f"Unsafe attribute {ast.unparse(node)!r} at line {node.lineno}; "
                    "external private/dunder attributes and file/system operations are forbidden"
                )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                node.func.attr == "plot"
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "self"
            ):
                raise ValueError(
                    f"Bound Scene method passed to plot at line {node.lineno}; "
                    "use a function/lambda wrapper to avoid deepcopy of Scene thread locks"
                )
            if node.func.attr == "next_section":
                if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant):
                    raise ValueError("Cue must be literal")
                cues.append((node.lineno, node.args[0].value))
            if node.func.attr == "play" and not any(
                k.arg == "run_time" for k in node.keywords
            ):
                raise ValueError("play needs explicit run_time")
            if (
                node.func.attr == "wait"
                and not node.args
                and not any(k.arg == "duration" for k in node.keywords)
            ):
                raise ValueError("wait needs explicit duration")
    if [name for _, name in sorted(cues)] != section_ids:
        raise ValueError("Cue order does not match storyboard")
    check_setup(tree)
    return True


def _cached(path):
    try:
        entry = json.loads(read(path))
    except (FileNotFoundError, ValueError):
        return {}
    return entry if isinstance(entry, dict) else {}


def _media_hash(metadata, cues):
    hashes = []
    for path in (metadata, *(cue["path"] for cue in cues)):
        with path.open("rb") as stream:
            hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
    return digest(hashes)


class SectionError(ValueError):
    pass


def _render(
    directory,
    code,
    sections,
    environment,
    preview,
    ctx,
    *,
    cancelled: Callable[[], bool],
):
    if cancelled():
        raise CancelledError
    stage = "preview" if preview else "final"
    work = directory / stage
    metadata = work / "sections/GeneratedScene.json"
    checkpoint = work / "render.json"
    key = digest([code, environment, preview])
    saved = _cached(checkpoint)
    if (
        saved.get("key") == key
        and not metadata.parent.is_symlink()
        and metadata.is_file(follow_symlinks=False)
    ):
        try:
            cues = section_cues(metadata, sections, ctx=ctx)
            media = _media_hash(metadata, cues)
        except (FileNotFoundError, ValueError):
            # Missing or damaged media is not evidence of bad generated code.
            pass
        else:
            if media == saved.get("media"):
                cache(stage, True)
                record(stage, "复用已检查的渲染结果．")
                return cues, media

    cache(stage, False)
    for timeout in (300, 900):
        timed_out = False
        try:
            with activity(stage) as block:
                try:
                    render_scene(
                        code,
                        work,
                        preview=preview,
                        timeout=timeout,
                        cancelled=cancelled,
                    )
                except subprocess.TimeoutExpired:
                    timed_out = True
                    block.diagnostic = "渲染超时"
                    raise
                if cancelled():
                    raise CancelledError
                try:
                    cues = section_cues(metadata, sections, ctx=ctx)
                except (FileNotFoundError, ValueError) as exc:
                    raise SectionError("Invalid rendered sections") from exc
            break
        except subprocess.TimeoutExpired:
            if not timed_out or timeout == 900:
                raise
            if cancelled():
                raise CancelledError
            report(StepOutcome.RETRY, "timeout")
            record(stage, "渲染超时，重试时将时限延长至 900 秒．")
    media = _media_hash(metadata, cues)
    write(checkpoint, {"key": key, "media": media})
    return cues, media
