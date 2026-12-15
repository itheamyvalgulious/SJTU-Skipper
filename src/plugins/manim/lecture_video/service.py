"""Coordinate scene workers and publish a matched video and subtitle pair."""

from __future__ import annotations

import errno
import json
import shutil
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from contextvars import copy_context
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from core.agent_types import IPCMethod
from core.scheduler import StepContext

from ..log import activity, current_log, record, scene_scope
from ..model import EDITOR_ROLE, REVIEW_ROLE, configured_model, resolve_role
from . import contracts
from .acceptance import check_video
from .compose import compose
from .pipeline import ContentRepairNeeded, plan, scene_inputs
from .render import check_runtime
from .storage import digest

if TYPE_CHECKING:
    from ..agents import SceneAgents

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


def _scenes(
    ctx, agents, source, outline, scenes, environment, run_dir, roles, max_rounds
):
    if log := current_log():
        log.reset_scenes(scenes)
    total = len(scenes) + 1
    ctx.report_progress(0, total, "项")
    ordered: dict[int, tuple[str, list[dict]]] = {}
    workers = min(ctx.quota["manim"], len(scenes))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}

        def submit(index):
            _check_cancelled(ctx)
            scene = scenes[index]
            inputs = scene_inputs(source, outline, scene)
            inputs["environment_info"] = environment
            inputs["neighbors"] = []
            for position, edge in ((index - 1, -1), (index + 1, 0)):
                if 0 <= position < len(scenes):
                    neighbor = scenes[position]
                    objective = dict(contracts.blocks(neighbor["markdown"], 3))[
                        "Objective"
                    ]
                    inputs["neighbors"].append(
                        json.dumps(
                            {
                                "scene_id": neighbor["id"],
                                "objective": objective,
                                "section": neighbor["sections"][edge],
                            },
                            ensure_ascii=False,
                        )
                    )
            with scene_scope(scene["id"]):
                future = pool.submit(
                    copy_context().run,
                    agents.generate_scene,
                    scene,
                    inputs,
                    run_dir,
                    ctx,
                    roles=roles,
                    max_rounds=max_rounds,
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
    return [ordered[i][0] for i in range(len(scenes))], [
        cue for i in range(len(scenes)) for cue in ordered[i][1]
    ]


def generate(ctx: StepContext, llm, run_dir: Path, agents: SceneAgents) -> None:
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
    _check_cancelled(ctx)
    max_rounds = agents.settings.get("manim.review_max_rounds")
    if max_rounds < 0:
        raise ValueError("审阅轮数上限不能为负数．")
    catalog = llm.call(IPCMethod.CATALOG)
    model = configured_model(llm, ctx, catalog=catalog)
    roles = {role: resolve_role(catalog, role) for role in (EDITOR_ROLE, REVIEW_ROLE)}
    feedback = ""
    rejected = set()
    while True:
        _check_cancelled(ctx)
        outline, board = plan(source, model, work, feedback=feedback)
        scenes = board["scenes"]
        try:
            timings, cues = _scenes(
                ctx,
                agents,
                source,
                outline,
                scenes,
                environment,
                work,
                roles,
                max_rounds,
            )
            merged = contracts.merge_timings(board, timings)
            try:
                contracts.storyboard(merged, len(source.splitlines()), outline)
            except contracts.ContractError as exc:
                raise ContentRepairNeeded(
                    json.dumps(
                        {
                            "error": str(exc),
                            "durations": {
                                s["id"]: contracts.parse_timing(t)["duration"]
                                for s, t in zip(scenes, timings, strict=True)
                            },
                        },
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                ) from exc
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
