import argparse
import importlib.util
import json
import os
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

from .ingest import discover
from .llm import Settings
from .pipeline import Pipeline
from .progress import activity, report, report_stage
from .storage import read, write


def build(pipeline, variant):
    from .quality import ContentRepairNeeded

    while True:
        try:
            return build_once(pipeline, variant)
        except ContentRepairNeeded as exc:
            if not pipeline.settings.auto_recover:
                raise
            pipeline.repair_content(str(exc))


def build_once(pipeline, variant):
    from .compose import compose, section_cues
    from .contracts import outline, storyboard
    from .policy import delivery_status, write_quality_report
    from .render import generate_scene

    pipeline.manifest["build_variant"] = variant
    pipeline.manifest["videos"] = "incomplete"
    pipeline.save()
    statuses = []
    for name in ("concise", "detailed") if variant == "both" else (variant,):
        course = outline(read(pipeline.run / "outline.md"), pipeline.lines)
        board = storyboard(
            read(pipeline.run / name / "storyboard.md"), pipeline.lines, course, name
        )
        workers = (
            len(board["scenes"])
            if pipeline.settings.workers == "all"
            else pipeline.settings.workers
        )
        parallel = workers > 1
        if pipeline.settings.workers == "all":
            report(f"Build {name}: {workers} workers for {len(board['scenes'])} scenes")
        if parallel:
            from .parallel import render_scenes

            render_scenes(pipeline, name, board["scenes"], workers)
        cues = []
        warnings = (
            [pipeline.manifest["content_warning"]]
            if pipeline.manifest.get("content_warning")
            else []
        )
        scene_start = 0.0
        for index, scene in enumerate(board["scenes"], 1):
            total = len(board["scenes"])
            report(f"Build {name}/{scene['id']} ({index}/{total})")
            if not parallel:
                report_stage(f"生成、审阅和渲染镜头 {index}/{total}（{scene['id']}）")
            if not parallel and not generate_scene(
                pipeline, name, scene["id"], preview=False, reuse_only=True
            ):
                generate_scene(pipeline, name, scene["id"], preview=True)
                generate_scene(pipeline, name, scene["id"], preview=False)
            state = pipeline.manifest["scenes"][name + "/" + scene["id"]]
            files = list(
                Path(state["directory"]).glob("media/**/sections/GeneratedScene.json")
            )
            if len(files) != 1:
                raise RuntimeError("Actual cue metadata missing or ambiguous")
            scene_cues = section_cues(files[0], scene["beats"])
            cues.extend(dict(cue, scene_id=scene["id"]) for cue in scene_cues)
            warning = state.get("final", {}).get("warning")
            if warning:
                warnings.append(dict(warning, scene_start_seconds=scene_start))
            timing = (
                state.get("final", {}).get("delivery", {}).get("timing_warnings", [])
            )
            if timing:
                warnings.append(
                    {
                        "scope": f"{name}/{scene['id']}/timing",
                        "verdict": "REVISE",
                        "details": "\n".join(timing),
                        "scene_start_seconds": scene_start,
                    }
                )
            scene_start += sum(c["end"] - c["start"] for c in scene_cues)
        report_stage("合并镜头并同步字幕")
        with activity(f"Assembling {name} video and subtitles"):
            measured = compose(cues, pipeline.run / name)
        from .acceptance import check_video

        report_stage("检查最终视频与字幕")
        with activity(f"Checking assembled {name} video"):
            acceptance = check_video(pipeline.run / name, name)
        fatal = [
            e
            for e in acceptance["errors"]
            if e not in ("Duration outside requested range", "Not 16:9")
        ]
        if fatal:
            raise RuntimeError("Assembled video acceptance failed: " + "; ".join(fatal))
        for error in acceptance["errors"]:
            warnings.append(
                {"scope": name + "/media", "verdict": "REVISE", "details": error}
            )
        status = delivery_status(pipeline.settings.auto_recover, warnings)
        statuses.append(status)
        write_quality_report(pipeline.run / name, status, warnings)
        write(
            pipeline.run / name / "manifest.json",
            {
                "status": status,
                "actual_seconds": measured,
                "human_review": "not_run",
                "visual_review": (
                    "warnings"
                    if warnings
                    else "sampled_model_pass"
                    if pipeline.settings.auto_recover
                    else "not_run"
                ),
                "quality_report": "quality-report.md",
                "warnings": len(warnings),
                "missing_scenes": [],
                "subtitle_timing": "section_videos",
            },
        )
    pipeline.manifest["videos"] = (
        "assembled_with_warnings"
        if "assembled_with_warnings" in statuses
        else statuses[-1]
    )
    pipeline.save()


def main():
    parser = argparse.ArgumentParser(
        description="Lecture planning first; generated code runs in a restricted sandbox"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("discover")
    scan.add_argument("--root", default="nlpnotes")
    sub.add_parser("doctor")
    verify = sub.add_parser("verify")
    verify.add_argument("--directory", required=True)
    verify.add_argument("--variant", choices=["concise", "detailed"])
    for name in ("plan", "resume", "render", "build", "review", "layout-test"):
        p = sub.add_parser(name)
        p.add_argument("--project", default=str(Path(__file__).resolve().parent))
        p.add_argument("--mock", action="store_true", default=None)
        p.add_argument(
            "--max-calls",
            type=int,
            default=None,
            help="Call allowance; soft in delivery mode, hard in fixed mode",
        )
        p.add_argument("--budget-policy", choices=["delivery", "fixed"], default=None)
        p.add_argument(
            "--max-execution-repairs",
            type=int,
            default=None,
            help="Per-scene execution repair ceiling in delivery mode",
        )
        p.add_argument(
            "--workers",
            choices=("1", "2", "3", "4", "all"),
            default=None,
            help="Parallel scenes after planning; all uses one worker per scene",
        )
        p.add_argument("--timeout", type=int, default=None)
        p.add_argument("--max-tokens", type=int, default=None)
        p.add_argument(
            "--reasoning-effort", choices=["none", "low", "high", "max"], default=None
        )
        p.add_argument(
            "--auto-recover",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="Bounded recovery: code tokens up to 131072, render deadline up to 900s; existing call cap applies",
        )
        if name == "build":
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--input")
            source.add_argument("--run-dir")
            p.add_argument("--out", default="outputs")
            p.add_argument(
                "--content-policy", choices=["first-draft", "review"], default=None
            )
        elif name == "plan":
            p.add_argument("--input", required=True)
            p.add_argument("--out", default="outputs")
        else:
            p.add_argument("--run-dir", required=True)
        if name == "plan":
            p.add_argument(
                "--until", choices=["outline", "storyboard", "review"], default="review"
            )
        if name in ("render", "build", "layout-test"):
            p.add_argument(
                "--variant",
                choices=["concise", "detailed"] + (["both"] if name == "build" else []),
                default="concise",
            )
        if name == "layout-test":
            p.add_argument(
                "--out",
                required=True,
                help="Separate trial directory; only this scene is rendered",
            )
            p.add_argument(
                "--reaudit",
                action="store_true",
                help="Review the cached baseline code in a new preview before deciding to repair",
            )
        if name in ("render", "layout-test"):
            p.add_argument("--scene", required=True)
            p.add_argument("--preview", action="store_true")
            p.add_argument(
                "--code-max-tokens",
                type=int,
                help="Persist a token limit for this scene only; preserve planning settings",
            )
            p.add_argument(
                "--render-timeout",
                type=int,
                help="Persist this scene sandbox deadline (30–1800 seconds)",
            )
            p.add_argument(
                "--repair-budget",
                type=int,
                help="Severe visual repairs for this scene (0–1); execution repairs use the total API budget",
            )
    args = parser.parse_args()
    try:
        if args.command == "verify":
            from .acceptance import check_video

            report = check_video(args.directory, args.variant)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if report["errors"]:
                raise SystemExit(1)
            return
        if args.command == "discover":
            items = discover(args.root)
            print(
                json.dumps(
                    {
                        "found": sum(1 + len(i["aliases"]) for i in items),
                        "unique": len(items),
                        "lectures": items,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if args.command == "doctor":
            print(
                json.dumps(
                    {
                        "python": sys.executable,
                        "version": sys.version,
                        "manim": bool(importlib.util.find_spec("manim")),
                        "executables": {
                            k: shutil.which(k)
                            for k in ("ffmpeg", "ffprobe", "latex", "dvisvgm", "docker")
                        },
                        "configured": {
                            k: bool(os.getenv(k))
                            for k in (
                                "DEEPSEEK_API_KEY",
                                "DEEPSEEK_BASE_URL",
                                "DEEPSEEK_MODEL",
                                "MANIM_IMAGE",
                            )
                        },
                    },
                    indent=2,
                )
            )
            return
        previous = (
            json.loads(read(Path(args.run_dir) / "manifest.json"))
            if getattr(args, "run_dir", None)
            else None
        )
        fresh_trial = (
            args.command == "layout-test"
            and not (Path(args.out) / "manifest.json").exists()
        )
        if args.command == "layout-test" and not fresh_trial:
            previous = json.loads(read(Path(args.out) / "manifest.json"))
        values = previous["settings"] if previous else asdict(Settings.environment())
        if args.command == "layout-test":
            values["auto_recover"] = True
            if fresh_trial:
                values["max_calls"] = 2
        if args.command == "build" and not previous:
            values["auto_recover"] = True
            values["budget_policy"] = "delivery"
        if args.command == "layout-test":
            values["budget_policy"] = "fixed"
        if previous:
            for field, variable in (
                ("base_url", "DEEPSEEK_BASE_URL"),
                ("model", "DEEPSEEK_MODEL"),
            ):
                if os.getenv(variable):
                    values[field] = os.environ[variable]
        for arg in (
            "mock",
            "max_calls",
            "timeout",
            "max_tokens",
            "reasoning_effort",
            "auto_recover",
            "workers",
            "budget_policy",
            "max_execution_repairs",
        ):
            value = getattr(args, arg)
            if value is not None:
                values[arg] = (
                    int(value) if arg == "workers" and value != "all" else value
                )
        settings = Settings(**values)
        if any(
            getattr(settings, k) <= 0 for k in ("max_calls", "timeout", "max_tokens")
        ):
            raise ValueError("Budgets and timeout must be positive")
        if (
            getattr(args, "code_max_tokens", None) is not None
            and args.code_max_tokens <= 0
        ):
            raise ValueError("Scene token budget must be positive")
        if (
            getattr(args, "render_timeout", None) is not None
            and not 30 <= args.render_timeout <= 1800
        ):
            raise ValueError("Render timeout must be between 30 and 1800 seconds")
        if (
            getattr(args, "repair_budget", None) is not None
            and not 0 <= args.repair_budget <= 1
        ):
            raise ValueError("Scene visual repair budget must be between 0 and 1")
        if args.command == "layout-test":
            if settings.mock or not settings.auto_recover or args.repair_budget == 0:
                raise ValueError(
                    "Layout trial needs live auto-recovery and one visual repair"
                )
            from .layout_trial import prepare_trial

            trial = prepare_trial(
                args.run_dir,
                args.out,
                args.variant,
                args.scene,
                settings,
                reaudit=args.reaudit,
            )
            pipeline = Pipeline(trial, settings, args.project)
        else:
            pipeline = (
                Pipeline(args.run_dir, settings, args.project)
                if previous
                else Pipeline.create(args.input, args.out, settings, args.project)
            )
        if args.command == "review":
            pipeline.review_candidates()
        elif args.command in ("render", "layout-test"):
            from .render import generate_scene

            if (
                args.code_max_tokens is not None
                or args.render_timeout is not None
                or args.repair_budget is not None
            ):
                from .contracts import outline, storyboard

                course = outline(read(pipeline.run / "outline.md"), pipeline.lines)
                board = storyboard(
                    read(pipeline.run / args.variant / "storyboard.md"),
                    pipeline.lines,
                    course,
                    args.variant,
                )
                if args.scene not in {s["id"] for s in board["scenes"]}:
                    raise ValueError("Unknown scene ID")
                state = pipeline.manifest.setdefault("scenes", {}).setdefault(
                    args.variant + "/" + args.scene, {}
                )
                for field in ("code_max_tokens", "render_timeout", "repair_budget"):
                    if getattr(args, field) is not None:
                        state[field] = getattr(args, field)
                pipeline.save()
            generate_scene(
                pipeline,
                args.variant,
                args.scene,
                args.preview or args.command == "layout-test",
            )
            state = pipeline.manifest["scenes"][args.variant + "/" + args.scene]
            pipeline.manifest["scene_result"] = dict(
                scene=args.variant + "/" + args.scene,
                **{
                    k: state.get(k)
                    for k in (
                        "status",
                        "video",
                        "subtitles",
                        "acceptance",
                        "visual_review",
                    )
                },
            )
            if args.command == "layout-test":
                pipeline.manifest["videos"] = (
                    "scene_preview_with_warnings"
                    if state.get("preview", {}).get("warning")
                    else "scene_preview_rendered"
                )
            pipeline.save()
            print(
                json.dumps(
                    {
                        k: state.get(k)
                        for k in (
                            "status",
                            "video",
                            "subtitles",
                            "actual_seconds",
                            "acceptance",
                        )
                    },
                    ensure_ascii=False,
                )
            )
        else:
            if args.command == "build":
                pipeline.manifest["build_variant"] = args.variant
                desired = (
                    ["concise", "detailed"]
                    if args.variant == "both"
                    else [args.variant]
                )
                if not pipeline.manifest.get("approved_hashes"):
                    pipeline.manifest["planning_variants"] = desired
                elif not set(desired) <= set(pipeline.manifest["approved_hashes"]):
                    raise ValueError(
                        "Requested variant has no approved storyboard; use a new --out for this scope"
                    )
                if args.content_policy is not None or not previous:
                    pipeline.manifest["content_policy"] = (
                        args.content_policy or "first-draft"
                    )
                pipeline.save()
            if not settings.mock and (
                args.command == "build"
                or (args.command == "resume" and previous.get("build_variant"))
            ):
                from .render import renderer_environment

                renderer_environment(pipeline.project)
            pipeline.plan(getattr(args, "until", "review"))
            if args.command == "build" or (
                args.command == "resume" and previous.get("build_variant")
            ):
                build(
                    pipeline,
                    getattr(
                        args,
                        "variant",
                        previous.get("build_variant") if previous else "both",
                    ),
                )
        print(
            json.dumps(
                {
                    "run_dir": str(pipeline.run.resolve()),
                    "status": pipeline.manifest["status"],
                    "videos": pipeline.manifest["videos"],
                    "scene_result": pipeline.manifest.get("scene_result"),
                    "calls": len(pipeline.manifest["calls"]),
                },
                ensure_ascii=False,
            )
        )
    except (RuntimeError, ValueError, OSError, SyntaxError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
