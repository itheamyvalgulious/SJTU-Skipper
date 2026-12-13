"""Synchronous worker entry point for a future web job queue; no HTTP framework needed."""

import time
from dataclasses import replace
from pathlib import Path

from .llm import DEFAULT_MAX_CALLS, Settings, TransientAPIError
from .pipeline import Pipeline
from .progress import report, report_stage


def generate_concise(
    input_path,
    output_root,
    *,
    settings=None,
    transport=None,
    max_calls=DEFAULT_MAX_CALLS,
    budget_policy="delivery",
    project=None,
):
    variant = "concise"
    from .cli import build
    from .render import renderer_environment

    project = Path(project or Path(__file__).resolve().parent)
    settings = replace(
        settings or Settings.environment(),
        auto_recover=True,
        max_calls=max_calls,
        budget_policy=budget_policy,
    )
    try:
        if not settings.mock:
            renderer_environment(
                project
            )  # Fail before paid planning if rendering is unavailable.
        client_options = {"transport": transport} if transport is not None else {}
        pipeline = Pipeline.create(
            input_path, output_root, settings, project, **client_options
        )
    except (RuntimeError, ValueError, OSError, SyntaxError) as exc:
        return {
            "status": "failed",
            "phase": "setup",
            "error": str(exc),
            "calls": 0,
            "retryable": False,
            "user_action_required": False,
            "operator_action_required": True,
        }
    if not pipeline.manifest.get("approved_hashes"):
        pipeline.manifest["planning_variants"] = [variant]
    pipeline.manifest.update(
        build_variant=variant, content_policy="first-draft", job_status="running"
    )
    pipeline.save()
    try:
        for attempt in range(3):
            try:
                report_stage("读取讲义并规划精简分镜")
                pipeline.plan()
                build(pipeline, variant)
                break
            except TransientAPIError as exc:
                if attempt == 2:
                    raise
                pipeline.manifest.update(job_status="retrying")
                pipeline.manifest.setdefault("job_retries", []).append(
                    {"attempt": attempt + 1, "error": str(exc)}
                )
                pipeline.save()
                report_stage("模型请求中断，正在从已保存的阶段续跑")
                report(
                    "Transient API failure: automatically resuming saved checkpoints"
                )
                time.sleep(2**attempt)
                pipeline.manifest["job_status"] = "running"
        result = {
            "status": pipeline.manifest["videos"],
            "run_dir": str(pipeline.run.resolve()),
            "video": str((pipeline.run / variant / "video.mp4").resolve()),
            "subtitles": str((pipeline.run / variant / "subtitles.srt").resolve()),
            "quality_report": str(
                (pipeline.run / variant / "quality-report.json").resolve()
            ),
            "calls": len(pipeline.manifest["calls"]),
            "user_action_required": False,
        }
        pipeline.manifest.update(job_status="completed", result=result)
        return result
    except (RuntimeError, ValueError, OSError, SyntaxError) as exc:
        retryable = isinstance(exc, TransientAPIError)
        result = {
            "status": "failed",
            "error": str(exc),
            "run_dir": str(pipeline.run.resolve()),
            "calls": len(pipeline.manifest["calls"]),
            "retryable": retryable,
            "user_action_required": False,
            "operator_action_required": not retryable,
        }
        if retryable:
            result["retry_after_seconds"] = 60
        pipeline.manifest.update(
            job_status="retry_pending" if retryable else "needs_operator", result=result
        )
        return result
    finally:
        pipeline.save()
