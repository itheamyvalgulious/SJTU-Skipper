"""Code preflight is not a sandbox. Execute only in Docker or WSL+bubblewrap."""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from dataclasses import replace
from pathlib import Path

from . import contracts
from .context import scene_context
from .layout import check_setup, component_context
from .llm import Client, IncompleteResponse, TransientAPIError, optional_work_allowed
from .policy import QUALITY_REVISIONS, VISUAL_REVISIONS
from .progress import activity, report
from .quality import (
    ContentRepairNeeded,
    QualityBlocked,
    VisualRepairNeeded,
    review_scene,
)
from .storage import digest, read, write


class ExecutionRecoveryExhausted(RuntimeError):
    """Persisted scene repair ceiling; operator failure, not an end-user command."""


class RenderTimeout(RuntimeError):
    """Resource deadline, not evidence that generated code is incorrect."""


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


def package_scene(destination, scene):
    """Require real cue boundaries before declaring a scene successfully rendered."""
    from .acceptance import check_video
    from .compose import compose, section_cues

    destination = Path(destination)
    metadata = list(destination.glob("media/**/sections/GeneratedScene.json"))
    if len(metadata) != 1:
        raise ValueError("Missing or ambiguous actual Manim section metadata")
    cues = section_cues(metadata[0], scene["beats"])
    timing_warnings = []
    for cue, beat in zip(cues, scene["beats"]):
        actual = cue["end"] - cue["start"]
        if abs(actual - beat["seconds"]) > max(0.2, beat["seconds"] * 0.05):
            timing_warnings.append(
                f"Cue {beat['id']} duration {actual:.3f}s differs from storyboard {beat['seconds']}s"
            )
    delivery = destination / "delivery"
    measured = compose(cues, delivery)
    report = check_video(delivery)
    if report["errors"]:
        raise ValueError(
            "Scene media acceptance failed: " + "; ".join(report["errors"])
        )
    return {
        "actual_seconds": measured,
        "video": str((delivery / "video.mp4").resolve()),
        "subtitles": str((delivery / "subtitles.srt").resolve()),
        "acceptance": report["status"],
        "timing_warnings": timing_warnings,
    }


def source_evidence(pipeline, scene_md):
    """Extract exact source lines referenced by the approved scene, keeping line IDs."""
    front = scene_md.split("\n### ", 1)[0]
    ranges = contracts.field(front, "Evidence")
    selected = set()
    for a, b in contracts.evidence(ranges, pipeline.lines):
        selected.update(range(a, b + 1))
    return "\n".join(
        f"L{i}: {line}"
        for i, line in enumerate(pipeline.source.splitlines(), 1)
        if i in selected
    )


def wsl_path(path):
    path = Path(path).resolve().as_posix()
    if len(path) < 3 or path[1] != ":":
        raise RuntimeError("WSL backend requires a Windows drive path")
    return "/mnt/" + path[0].lower() + path[2:]


def wsl_command(project):
    launcher = Path(project) / "scripts/wsl_render.py"
    if os.name != "nt":
        return [sys.executable, str(launcher)]
    return ["wsl.exe", "-d", "Ubuntu", "--", "/usr/bin/python3", wsl_path(launcher)]


def renderer_environment(project):
    config_path = Path(project) / "render-config.json"
    config = json.loads(read(config_path)) if config_path.exists() else {}
    env = {
        "renderer": "Manim Community Edition",
        "backend": os.getenv("LECTURE_RENDER_BACKEND", config.get("backend", "docker")),
        "image": os.getenv("MANIM_IMAGE", config.get("image", "")),
        "font": os.getenv("MANIM_FONT", config.get("font", "")),
    }
    if env["backend"] == "wsl":
        result = subprocess.run(
            wsl_command(project) + ["--fingerprint"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=40,
        )
        if result.returncode:
            raise RuntimeError(
                "WSL environment unavailable; run scripts/wsl_render.py --probe"
            )
        env.update(fingerprint=result.stdout.strip(), manim_version="0.19.0")
    elif env["backend"] != "docker":
        raise RuntimeError("Unsupported render backend")
    elif not env["image"] or not shutil.which("docker"):
        raise RuntimeError(
            "Render environment unavailable: configure WSL in render-config.json or Docker / MANIM_IMAGE; no code-generation request sent"
        )
    elif not (env["image"].startswith("sha256:") or "@sha256:" in env["image"]):
        raise RuntimeError("MANIM_IMAGE must be an immutable image ID/digest")
    return env


def render_wsl(code, destination, project, preview=True, timeout=300):
    if not 30 <= timeout <= 1800:
        raise ValueError("Render timeout must be between 30 and 1800 seconds")
    destination = Path(destination).resolve()
    write(destination / "scene.py", code)
    from .layout import install_component

    install_component(destination, project)
    command = (
        wsl_command(project)
        + [
            "--work",
            (wsl_path(destination) if os.name == "nt" else str(destination)),
            "--timeout",
            str(timeout),
        ]
        + (["--preview"] if preview else [])
    )
    log = destination / "render.log"
    try:
        with (
            activity(f"WSL render ({'preview' if preview else 'final'}); log: {log}"),
            log.open("wb") as stream,
        ):
            result = subprocess.run(
                command,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=timeout + 60,
                check=False,
            )
            if result.returncode:
                detail = log.read_text(encoding="utf-8", errors="replace")[-8000:]
                program_error = re.search(
                    r"^\s*(?:[\w.]*Error|[\w.]*Exception):", detail, re.MULTILINE
                )
                if "Finished with result: timeout" in detail and not program_error:
                    raise RenderTimeout(
                        f"Render deadline {timeout}s reached; no LLM repair requested. "
                        "Use render --scene ID --render-timeout SECONDS. See "
                        + str(log)
                    )
                raise RuntimeError(detail)
    except subprocess.TimeoutExpired:
        raise RenderTimeout(
            f"WSL render timeout; service cgroup deadline is {timeout}s; see {log}"
        ) from None
    return "wsl-bubblewrap"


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


def render_docker(code, destination, image, preview=True, timeout=300, project=None):
    if not image or not shutil.which("docker"):
        raise RuntimeError(
            "Rendering blocked: Docker and an explicitly configured local MANIM_IMAGE are required; no host execution fallback"
        )
    if not (image.startswith("sha256:") or "@sha256:" in image):
        raise RuntimeError(
            "MANIM_IMAGE must be an immutable image ID/digest, not a mutable tag"
        )
    # Do not pull images or mount project, source, credentials or Docker socket.
    identity = subprocess.run(
        ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout.strip()
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    write(destination / "scene.py", code)
    from .layout import install_component

    install_component(destination, project or Path(__file__).resolve().parent)
    name = "lecture-" + uuid.uuid4().hex
    command = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=128",
        "--memory=2g",
        "--cpus=2",
        "--user=1000:1000",
        "--tmpfs",
        "/tmp:rw,nosuid,size=512m",
        "--env",
        "HOME=/tmp",
        "--mount",
        f"type=bind,source={destination},target=/work",
        "--workdir=/work",
        "--entrypoint=manim",
        identity,
        "-ql" if preview else "-qh",
        "--save_sections",
        "--disable_caching",
        "--media_dir=/work/media",
        "--resolution",
        "854,480" if preview else "1920,1080",
        "/work/scene.py",
        "GeneratedScene",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", name], capture_output=True, timeout=30, check=False
        )
        raise RenderTimeout("Render timeout; no LLM repair requested") from None
    write(destination / "render.log", result.stdout[-16000:] + result.stderr[-16000:])
    if result.returncode:
        raise RuntimeError(result.stderr[-6000:] or "Render failed; see render.log")
    return identity


def generate_scene(
    pipeline, variant, scene_id, preview=True, repairs=1, reuse_only=False
):
    manifest = pipeline.manifest
    if (
        manifest["status"] not in ("planned", "planned_with_warnings")
        or pipeline.settings.mock
    ):
        raise RuntimeError(
            "A live reviewed planning run is required; MOCK/unreviewed plans cannot generate video"
        )
    outline = read(pipeline.run / "outline.md")
    board = read(pipeline.run / variant / "storyboard.md")
    if (
        digest(board.encode()) != manifest["approved_hashes"][variant]
        or digest(outline.encode()) != manifest["approved_outline"]
    ):
        raise RuntimeError("Approved content changed; rerun content review")
    course = contracts.outline(outline, pipeline.lines)
    parsed = contracts.storyboard(board, pipeline.lines, course, variant)
    scene = next((s for s in parsed["scenes"] if s["id"] == scene_id), None)
    if scene is None:
        raise ValueError("Unknown scene ID")
    env = renderer_environment(pipeline.project)
    component = component_context(pipeline.project)
    env["layout_version"] = component["version"]
    data = {
        "scene_md": scene["markdown"],
        "notation_context": scene_context(outline, scene["markdown"]),
        "relevant_source": source_evidence(pipeline, scene["markdown"]),
        "environment_info": env,
    }

    def code_prompt(stage):
        return (
            pipeline.prompt(stage, True)
            + "\n\nRequired runtime contract:\n"
            + component["api"]
        )

    scene_state = manifest.setdefault("scenes", {}).setdefault(
        variant + "/" + scene_id, {}
    )
    repairs = min(VISUAL_REVISIONS, scene_state.get("repair_budget", repairs))
    render_timeout = scene_state.get("render_timeout", 300)
    settings = replace(
        pipeline.settings,
        max_tokens=scene_state.get("code_max_tokens", pipeline.settings.max_tokens),
        timeout=scene_state.get("code_timeout", pipeline.settings.timeout),
    )
    client = (
        pipeline.client
        if settings == pipeline.settings
        else Client(
            settings,
            pipeline.run / "cache",
            manifest["calls"],
            pipeline.save,
            **pipeline.client_options,
        )
    )
    dependency_key = digest(
        {
            "data": data,
            "prompt": code_prompt("manim-generation"),
            "settings": settings.generation_config(),
        }
    )
    repair_key = digest(
        {
            "data": data,
            "model": settings.model,
            "base_url": settings.base_url,
            "prompt": code_prompt("error-repair"),
        }
    )
    limits = scene_state.setdefault("repair_limits", {})
    repair_state = limits.setdefault(repair_key, {})
    # The scene budget spans all prompt and dependency keys.
    scene_state["quality_repairs_used"] = sum(
        c.get("quality_used", 0) for c in limits.values()
    )
    mode = "preview" if preview else "final"

    def review_current(destination):
        if not pipeline.settings.auto_recover:
            return None
        try:
            review_scene(pipeline, variant, scene, code, destination, mode, env)
            return None
        except ContentRepairNeeded as exc:
            if (
                manifest.get("content_policy") != "first-draft"
                and manifest.get("content_revisions_used", 0) < QUALITY_REVISIONS
            ):
                raise
            detail, verdict = str(exc), "REVISE"
        except VisualRepairNeeded as exc:
            if scene_state["quality_repairs_used"] < repairs and optional_work_allowed(
                pipeline.settings, manifest["calls"], reserve=1
            ):
                raise
            detail, verdict = str(exc), "REVISE"
        except QualityBlocked as exc:
            detail, verdict = str(exc), exc.verdict
        warning = {
            "scope": f"{variant}/{scene_id}/{mode}",
            "verdict": verdict,
            "details": detail,
            "review": scene_state.get("quality", {}).get(mode, {}).get("review")
            if verdict != "UNAVAILABLE"
            else None,
            "quality_repairs": scene_state["quality_repairs_used"],
            "reason": "Continuing with unresolved quality findings",
        }
        report(
            f"{variant}/{scene_id} {mode}: delivered with quality warnings ({verdict})"
        )
        return warning

    def recover_event(kind, **details):
        scene_state.setdefault("recovery_events", []).append(dict(kind=kind, **details))
        pipeline.save()
        report(f"{variant}/{scene_id}: automatic recovery {kind} {details}")

    def code_call(stage, payload):
        nonlocal settings, client, dependency_key
        try:
            return client.call(stage, code_prompt(stage), payload)

        except IncompleteResponse as exc:
            if not (
                pipeline.settings.auto_recover
                and exc.reason == "length"
                and settings.max_tokens < 131072
            ):
                raise
            scene_state["code_max_tokens"] = 131072
            scene_state["code_timeout"] = max(settings.timeout, 1800)
            settings = replace(
                settings, max_tokens=131072, timeout=max(settings.timeout, 1800)
            )
            recover_event("code_token_limit", max_tokens=131072)
            client = Client(
                settings,
                pipeline.run / "cache",
                manifest["calls"],
                pipeline.save,
                **pipeline.client_options,
            )
            dependency_key = digest(
                {
                    "data": data,
                    "prompt": code_prompt("manim-generation"),
                    "settings": settings.generation_config(),
                }
            )
            return client.call(stage, code_prompt(stage), payload)

    def repair_code(feedback, category="CODE"):
        if (
            pipeline.settings.budget_policy == "fixed"
            and len(manifest["calls"]) >= pipeline.settings.max_calls
        ):
            raise RuntimeError(
                "Run call budget exhausted; no additional repair requested"
            )
        if category == "CODE" and pipeline.settings.budget_policy == "delivery":
            used = sum(c.get("execution_used", 0) for c in limits.values())
            if used >= pipeline.settings.max_execution_repairs:
                raise ExecutionRecoveryExhausted(
                    f"{variant}/{scene_id}: execution repair ceiling reached; checkpoint retained for operator recovery"
                )
        if category == "VISUAL" and scene_state["quality_repairs_used"] >= repairs:
            raise RuntimeError(
                "Quality repair limit reached; expected delivery with warnings"
            )
        history = repair_state.setdefault("feedback_history", [])
        history.append({"category": category, "feedback": feedback})
        counter = "quality_used" if category == "VISUAL" else "execution_used"
        repair_state[counter] = repair_state.get(counter, 0) + 1
        attempt = repair_state.get("quality_used", 0) + repair_state.get(
            "execution_used", 0
        )
        if category == "VISUAL":
            scene_state["quality_repairs_used"] += 1
        recover_event(category + "_repair", attempt=attempt)
        payload = dict(
            data,
            original_code=code,
            stage=category,
            stderr=feedback[-6000:],
            review_feedback="\n\n".join(
                f"{item['category']}:\n{item['feedback']}" for item in history
            ),
            repair_history=list(history),
            repair_attempt=attempt,
        )
        scene_state["repair_request"] = {"key": repair_key, "payload": payload}
        pipeline.save()
        return finish_repair(payload)

    def finish_repair(payload):
        repaired = code_call("error-repair", payload)
        path = (
            pipeline.run
            / variant
            / "scenes"
            / "candidates"
            / f"{scene_id}-{digest(repaired.encode())[:16]}.txt"
        )
        write(path, repaired)
        scene_state["pending_code"] = {
            "key": repair_key,
            "path": str(path.resolve()),
            "hash": digest(repaired.encode()),
        }
        scene_state.pop("repair_request", None)
        pipeline.save()
        return repaired

    checkpoint = scene_state.get("successful_code", {})
    saved = pipeline.run / variant / "scenes" / f"{scene_id}.py"
    pending = scene_state.get("pending_code", {})
    pending_path = Path(pending.get("path", "."))
    request = scene_state.get("repair_request", {})
    if request.get("key") == repair_key:
        code = finish_repair(request["payload"])
    elif (
        pending.get("key") == repair_key
        and pending_path.is_file()
        and digest(pending_path.read_bytes()) == pending.get("hash")
    ):
        code = read(pending_path)
    elif (
        checkpoint.get("dependency_key") == dependency_key
        and saved.exists()
        and digest(saved.read_bytes()) == checkpoint.get("hash")
    ):
        report(f"{variant}/{scene_id}: using successful code")
        code = read(saved)
    elif scene_state.get("layout_seed"):
        # An explicit isolated trial can start from previously rendered code and its review.
        seed = scene_state["layout_seed"]
        seed_path = Path(seed["code"])
        if digest(seed_path.read_bytes()) != seed["hash"]:
            raise ValueError("Layout trial seed code changed")
        code = read(seed_path)
        if not seed.get("reaudit"):
            if scene_state["quality_repairs_used"] >= repairs:
                raise RuntimeError(
                    "Layout trial repair already attempted; resume pending code or inspect failed API call"
                )
            code = repair_code(read(Path(seed["review"])), "VISUAL")
    else:
        if reuse_only:
            return False
        try:
            code = code_call("manim-generation", data)
            path = (
                pipeline.run
                / variant
                / "scenes"
                / "candidates"
                / f"{scene_id}-{digest(code.encode())[:16]}.txt"
            )
            write(path, code)
            scene_state["pending_code"] = {
                "key": repair_key,
                "path": str(path.resolve()),
                "hash": digest(code.encode()),
            }
            # An earlier environment block must not prevent repair of real render errors.
            scene_state["status"] = "code_ready"
            pipeline.save()
        except Exception as exc:
            scene_state.update(status="failed", error=str(exc))
            pipeline.save()
            raise
    render_key = digest(
        {
            "code": code,
            "scene": scene,
            "environment": env,
            "mode": mode,
            "renderer_version": 4,
        }
    )
    cached = scene_state.get(mode, {})
    pending_feedback = None
    if (
        cached.get("key") == render_key
        and cached.get("files")
        and all(
            Path(p).is_file() and digest(Path(p).read_bytes()) == h
            for p, h in cached["files"].items()
        )
    ):
        try:
            cached["warning"] = review_current(cached["directory"])
        except VisualRepairNeeded as exc:
            pending_feedback = str(exc)
        if pending_feedback is None:
            scene_state.update(
                status="preview_rendered" if preview else "rendered",
                directory=cached["directory"],
                **cached.get("delivery", {}),
            )
            scene_state["visual_review"] = (
                "warnings"
                if cached.get("warning")
                else "sampled_model_pass"
                if pipeline.settings.auto_recover
                else "not_run"
            )
            pipeline.save()
            report(f"{variant}/{scene_id} {mode}: cached video verified")
            return True
    if reuse_only:
        return False
    try:
        # Unique attempt IDs prevent repeated identical model replies from looping on cache hits forever.
        steps = (
            pipeline.settings.max_execution_repairs + VISUAL_REVISIONS + 1
            if pipeline.settings.budget_policy == "delivery"
            else pipeline.settings.max_calls + 1
        )
        for attempt in range(steps):
            if pending_feedback is not None:
                code = repair_code(pending_feedback, "VISUAL")
                pending_feedback = None
            write(
                pipeline.run
                / variant
                / "scenes"
                / "responses"
                / f"{scene_id}-{digest(code.encode())[:16]}.txt",
                code,
            )
            try:
                code = normalize_code(code)
                write(
                    pipeline.run
                    / variant
                    / "scenes"
                    / f"{scene_id}.attempt-{attempt}.py",
                    code,
                )
                check_code(code, [b["id"] for b in scene["beats"]])
                if env["backend"] == "docker" and (
                    not env["image"] or not shutil.which("docker")
                ):
                    scene_state["status"] = "code_ready_render_blocked"
                    raise RuntimeError(
                        "Render blocked: Docker / MANIM_IMAGE missing. Generated code saved for review."
                    )
                if env["backend"] == "docker" and not (
                    env["image"].startswith("sha256:") or "@sha256:" in env["image"]
                ):
                    scene_state["status"] = "code_ready_render_blocked"
                    raise RuntimeError(
                        "MANIM_IMAGE must be an immutable image ID/digest"
                    )
                dest = (
                    pipeline.run
                    / variant
                    / ("preview" if preview else "clips")
                    / scene_id
                    / f"attempt-{attempt}-{digest(code.encode())[:12]}"
                )

                def render_once(code, dest, render_timeout):
                    return (
                        render_wsl(
                            code,
                            dest,
                            pipeline.project,
                            preview,
                            timeout=render_timeout,
                        )
                        if env["backend"] == "wsl"
                        else render_docker(
                            code,
                            dest,
                            env["image"],
                            preview,
                            timeout=render_timeout,
                            project=pipeline.project,
                        )
                    )

                try:
                    identity = render_once(code, dest, render_timeout)
                except RenderTimeout:
                    if not pipeline.settings.auto_recover or render_timeout >= 900:
                        raise
                    log = dest / "render.log"
                    if log.exists():
                        write(dest / "render-timeout.log", log.read_bytes())
                    render_timeout = 900
                    scene_state["render_timeout"] = render_timeout
                    recover_event("render_deadline", seconds=render_timeout)
                    identity = render_once(code, dest, render_timeout)
                with activity(f"{variant}/{scene_id} {mode}: media acceptance"):
                    delivery = package_scene(dest, scene)
                warning = review_current(dest)
                write(pipeline.run / variant / "scenes" / f"{scene_id}.py", code)
                scene_state.update(
                    status="preview_rendered" if preview else "rendered",
                    directory=str(dest.resolve()),
                    image=identity,
                    code_hash=digest(code.encode()),
                    visual_review=(
                        "warnings"
                        if warning
                        else "sampled_model_pass"
                        if pipeline.settings.auto_recover
                        else "not_run"
                    ),
                    **delivery,
                )
                scene_state["successful_code"] = {
                    "dependency_key": dependency_key,
                    "hash": digest(code.encode()),
                }
                scene_state.pop("error", None)
                scene_state.pop("pending_code", None)
                render_key = digest(
                    {
                        "code": code,
                        "scene": scene,
                        "environment": env,
                        "mode": mode,
                        "renderer_version": 4,
                    }
                )
                scene_state[mode] = {
                    "key": render_key,
                    "directory": str(dest.resolve()),
                    "delivery": delivery,
                    "warning": warning,
                    "files": {
                        str(p.resolve()): digest(p.read_bytes())
                        for p in dest.rglob("*")
                        if p.is_file()
                    },
                }
                return True
            except (ContentRepairNeeded, TransientAPIError):
                raise
            except RenderTimeout as exc:
                if not pipeline.settings.auto_recover:
                    scene_state["status"] = "render_timeout"
                    raise
                code = repair_code(code_error_details(exc), "CODE")
            except (ValueError, SyntaxError, RuntimeError) as exc:
                if scene_state.get("status") == "code_ready_render_blocked":
                    raise
                feedback = code_error_details(exc)
                code = repair_code(
                    feedback,
                    "VISUAL" if isinstance(exc, VisualRepairNeeded) else "CODE",
                )
        raise RuntimeError(
            "Execution recovery step limit reached; no scene omitted or marked complete"
        )
    except Exception as exc:
        if scene_state.get("status") not in (
            "code_ready_render_blocked",
            "render_timeout",
            "repair_exhausted",
        ):
            scene_state["status"] = "failed"
        scene_state["error"] = str(exc)
        raise
    finally:
        pipeline.save()
