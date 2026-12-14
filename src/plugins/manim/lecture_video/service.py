"""Coordinate scene workers and publish a matched video and subtitle pair."""

import errno
import shutil
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from contextvars import copy_context
from pathlib import Path
from tempfile import TemporaryDirectory

from core.scheduler import StepContext

from ..log import activity, record, scene_scope
from ..model import configured_model
from .acceptance import check_video
from .compose import compose
from .pipeline import plan, scene_inputs
from .quality import ContentRepairNeeded
from .render import check_runtime
from .scene import generate_scene
from .storage import digest

MEDIA = ("subtitles.vtt", "video.mp4")


def _check_cancelled(ctx: StepContext) -> None:
    if ctx.is_cancelled():
        raise CancelledError


@contextmanager
def _publication(run_dir: Path, output: Path):
    with TemporaryDirectory(dir=run_dir) as temp:
        backup = Path(temp)
        for name in MEDIA:
            target = output / name
            if target.is_file(follow_symlinks=False):
                try:
                    (backup / name).hardlink_to(target)
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
                    shutil.copyfile(target, backup / name)
        try:
            yield
        except BaseException:
            for name in MEDIA:
                saved, target = backup / name, output / name
                if not saved.exists():
                    target.unlink(missing_ok=True)
                elif not target.exists() or not saved.samefile(target):
                    shutil.move(saved, target)
            raise
    shutil.rmtree(run_dir)


def _scenes(ctx, model, source, outline, scenes, environment, run_dir):
    total = len(scenes) + 1
    ctx.report_progress(0, total, "项")
    ordered = [[] for _ in scenes]
    workers = min(ctx.quota["manim"], len(scenes))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}

        def submit(index):
            _check_cancelled(ctx)
            scene = scenes[index]
            inputs = scene_inputs(source, outline, scene)
            inputs["environment_info"] = environment
            with scene_scope(scene["id"]):
                future = pool.submit(
                    copy_context().run,
                    generate_scene,
                    scene,
                    inputs,
                    model,
                    run_dir,
                    ctx,
                )
            pending[future] = index

        try:
            for index in range(workers):
                submit(index)
            done = 0
            while pending:
                future = next(as_completed(pending))
                ordered[pending.pop(future)] = future.result()
                done += 1
                ctx.report_progress(done, total, "项")
                if done + workers <= len(scenes):
                    submit(done + workers - 1)
        finally:
            for future in pending:
                future.cancel()
    return [cue for group in ordered for cue in group]


def generate(ctx: StepContext, llm, run_dir: Path) -> None:
    snapshot = ctx.workspace.path("note_knowledge.md", phase="note").read_bytes()
    source = snapshot.decode("utf-8-sig")
    if not source.strip():
        raise ValueError("The published lecture is empty.")
    key = digest(snapshot)
    work = run_dir / key
    if run_dir.exists() and not work.exists():
        shutil.rmtree(run_dir)
    work.mkdir(parents=True, exist_ok=True)
    with activity("runtime"):
        environment = check_runtime(ctx.is_cancelled)
    model = configured_model(llm, ctx)
    feedback = ""
    rejected = set()
    while True:
        _check_cancelled(ctx)
        outline, board = plan(source, model, work, feedback=feedback)
        scenes = board["scenes"]
        try:
            cues = _scenes(ctx, model, source, outline, scenes, environment, work)
            break
        except ContentRepairNeeded as exc:
            feedback = str(exc)
            if feedback in rejected:
                raise
            rejected.add(feedback)

    _check_cancelled(ctx)
    output = ctx.workspace.phase_dir
    with TemporaryDirectory(dir=work) as temp:
        directory = Path(temp)
        with activity("compose"):
            compose(cues, directory, ctx=ctx)
        with activity("acceptance"):
            issues = check_video(directory, ctx=ctx)
        if issues:
            record("acceptance", "成片时长不在 180 至 300 秒的目标范围内．")
        warnings = len(issues) + sum(cue.get("warnings", 0) for cue in cues)
        if warnings:
            ctx.runtime.scheduler.report_phase_progress(
                ctx.scope.id, "manim", "warnings", {"completed": warnings, "unit": "条"}
            )
        _check_cancelled(ctx)
        for name in MEDIA:
            path = ctx.workspace.path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(directory / name, path)
    ctx.resources.acquire("publication", lambda: _publication(run_dir, output))
    if digest((output.parent / "note/note_knowledge.md").read_bytes()) != key:
        raise RuntimeError("The lecture changed during video generation.")
    _check_cancelled(ctx)
    ctx.report_progress(len(scenes) + 1, len(scenes) + 1, "项")
