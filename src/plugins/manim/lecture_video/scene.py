"""Generate one approved scene. Only the sandbox renderer executes model code."""

import ast
import hashlib
import json
import re
import subprocess
from concurrent.futures import CancelledError
from pathlib import Path

from core.scheduler import StepContext, StepOutcome

from ..log import activity, cache, record, report
from ..model import VideoModel
from . import pipeline, quality
from .compose import section_cues
from .layout import check_setup, component_context
from .render import render_scene
from .storage import digest, read, write

_PROJECT = Path(__file__).resolve().parent
_EXECUTION_REPAIRS = 8
_VISUAL_REPAIRS = 1


def code_error_details(error):
    if isinstance(error, SyntaxError):
        line = (error.text or "").rstrip()
        caret = " " * max(0, (error.offset or 1) - 1) + "^"
        return f"{type(error).__name__}: {error.msg}; line {error.lineno}, column {error.offset}\n{line}\n{caret}"
    return f"{type(error).__name__}: {error}"


def normalize_code(response):
    """Remove exactly one complete outer Python fence; never extract partial snippets."""
    text = response.strip()
    match = re.fullmatch(
        r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```", text, re.DOTALL | re.IGNORECASE
    )
    if match:
        body = match[1]
        if re.search(r"^\s*```", body, re.MULTILINE):
            raise ValueError(
                "Multiple code fences; expected a single complete Python program"
            )
        return body + "\n"
    if text.startswith("```"):
        raise ValueError("Incomplete or unsupported code fence")
    return text + "\n"


def check_code(code, beats):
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
    if [name for _, name in sorted(cues)] != beats:
        raise ValueError("Cue order does not match storyboard")
    check_setup(tree)
    return True


class ExecutionRecoveryExhausted(RuntimeError):
    """The scene still cannot render after all execution repairs."""


def _cancelled(ctx):
    if ctx.is_cancelled():
        raise CancelledError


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


def _render(directory, code, beats, environment, preview, ctx):
    _cancelled(ctx)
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
            cues = section_cues(metadata, beats, ctx=ctx)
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
                        cancelled=ctx.is_cancelled,
                    )
                except subprocess.TimeoutExpired:
                    timed_out = True
                    block.diagnostic = "渲染超时"
                    raise
                cues = section_cues(metadata, beats, ctx=ctx)
            break
        except subprocess.TimeoutExpired:
            if not timed_out or timeout == 900:
                raise
            _cancelled(ctx)
            report(StepOutcome.RETRY, "timeout")
            record(stage, "渲染超时，重试时将时限延长至 900 秒．")
    media = _media_hash(metadata, cues)
    write(checkpoint, {"key": key, "media": media})
    return cues, media


def _produce(scene, context, model, ctx, directory, environment, code, can_repair):
    beats = scene["beats"]
    with activity("code-check") as block:
        try:
            program = normalize_code(code)
            check_code(program, [beat["id"] for beat in beats])
        except (SyntaxError, ValueError):
            block.diagnostic = "代码检查未通过"
            raise
    preview, media = _render(directory, program, beats, environment, True, ctx)
    _cancelled(ctx)
    try:
        warnings = quality.review_scene(
            scene, context, model, ctx, program, preview, media, directory
        )
    except quality.VisualRepairNeeded:
        if can_repair:
            raise
        warnings = quality.review_warning("视觉修复后仍有画面问题．")

    cues, _ = _render(directory, program, beats, environment, False, ctx)
    _cancelled(ctx)
    for cue, beat in zip(cues, beats, strict=True):
        expected = beat["seconds"]
        if abs(cue["end"] - cue["start"] - expected) > max(0.2, expected * 0.05):
            warnings += 1
            record("final", f"{beat['id']} 的实际时长与分镜时长偏差超出范围．")
    if warnings:
        cues[0]["warnings"] = warnings
    return cues


def generate_scene(
    scene: dict, context: dict, model: VideoModel, run_dir: Path, ctx: StepContext
) -> list[dict]:
    """Resume one approved scene, including any interrupted repair request."""
    _cancelled(ctx)
    directory = run_dir / "scenes" / scene["id"]
    component = component_context(_PROJECT)
    layout = "\n\nRequired runtime contract:\n" + component["api"]
    generation = pipeline.prompt("manim-generation", True) + layout
    repair = pipeline.prompt("error-repair", True) + layout
    environment = [context["environment_info"], component["version"]]
    key = digest([scene, context, model.identity, generation, component["version"]])
    repair_key = digest([key, repair])

    # Counts belong to the scene, not to a particular model or revision of the plan.
    budget = directory / "repairs.json"
    state = json.loads(read(budget)) if budget.exists() else {"CODE": 0, "VISUAL": 0}
    candidate = directory / "code.json"
    saved = _cached(candidate)
    code = saved.get("code")
    source = saved.get("source")
    if (
        not isinstance(code, str)
        or source not in (key, repair_key)
        or saved.get("hash") != digest([source, code, saved.get("attempt")])
    ):
        cache("manim-generation", False)
        code = model.generate("manim-generation", generation, context)
        saved = {"source": key, "code": code, "hash": digest([key, code, None])}
        write(candidate, saved)
    else:
        cache("manim-generation", True)
        record("manim-generation", "复用镜头代码．")

    pending = state.get("pending")
    if pending and pending["input"] != digest([repair_key, saved["hash"]]):
        pending = None
    while True:
        _cancelled(ctx)
        if pending:
            stage = pending["stage"]
            feedback = pending["feedback"]
            data = dict(
                context,
                original_code=code,
                stage=stage,
                stderr=feedback[-6000:],
                review_feedback=feedback,
                repair_attempt=state[stage],
            )
            if stage == "CODE":
                report(StepOutcome.RETRY, "code")
                record("error-repair", f"开始第 {state[stage]} 次代码修复．")
            else:
                report(StepOutcome.RETRY, "visual")
                record("error-repair", f"开始第 {state[stage]} 次视觉修复．")
            code = model.generate("error-repair", repair, data)
            # Even an identical reply completes this attempt. If interrupted between
            # the two writes, its hash no longer matches the pending input.
            attempt = state["CODE"] + state["VISUAL"]
            saved = {
                "source": repair_key,
                "code": code,
                "attempt": attempt,
                "hash": digest([repair_key, code, attempt]),
            }
            write(candidate, saved)
            del state["pending"]
            write(budget, state)

        try:
            return _produce(
                scene,
                context,
                model,
                ctx,
                directory,
                environment,
                code,
                state["VISUAL"] < _VISUAL_REPAIRS,
            )
        except quality.VisualRepairNeeded as exc:
            stage, feedback = "VISUAL", str(exc)
        except (ValueError, SyntaxError) as exc:
            feedback = code_error_details(exc)
            if state["CODE"] >= _EXECUTION_REPAIRS:
                raise ExecutionRecoveryExhausted(f"{scene['id']}: {feedback}") from exc
            stage = "CODE"

        _cancelled(ctx)
        state[stage] += 1
        pending = {
            "input": digest([repair_key, saved["hash"]]),
            "stage": stage,
            "feedback": feedback,
        }
        state["pending"] = pending
        write(budget, state)
