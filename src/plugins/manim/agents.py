import json
import shutil
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Lock

from core.agent_types import AgentEventType, AgentToolName
from core.context import user_context
from core.scheduler import StepContext

from .lecture_video.contracts import parse_timing
from .lecture_video.layout import component_context
from .lecture_video.pipeline import ContentRepairNeeded, prompt
from .lecture_video.scene import _cached, _render, scene_workspace
from .lecture_video.storage import digest, write
from .lecture_video.tools import SceneTools
from .log import SceneState, activity, current_log, record
from .model import EDITOR_ROLE, REVIEW_ROLE


class SceneAgents:
    def __init__(self, agent, settings):
        self.agent = agent
        self.settings = settings
        self.lock = Lock()
        self.active: dict[str, SceneTools] = {}
        self.closed = False

    def lookup(self, session_id: str) -> SceneTools | None:
        with self.lock:
            return self.active.get(session_id)

    def close(self):
        with self.lock:
            self.closed = True
            sessions = list(self.active.items())
        for sid, tools in sessions:
            with user_context(tools.ctx.user_id):
                try:
                    self.agent.cancel(sid)
                except KeyError:
                    # The worker can close its session after the snapshot.
                    continue

    @contextmanager
    def session(self, tools, scene_id, workspace, system, review):
        ctx = tools.ctx
        with self.lock:
            if self.closed or ctx.is_cancelled():
                raise CancelledError
        session = self.agent.create_session(
            name=f"{ctx.class_id}-{scene_id}",
            class_id=ctx.class_id,
            workspace=workspace,
            role=EDITOR_ROLE,
            system_prompt=system,
            tools=list(AgentToolName),
            meta={
                "phase": ctx.phase,
                "step_id": f"{ctx.step_id}/{scene_id}",
                "review": review,
            },
        )
        sid = session.id

        def cancel():
            with user_context(ctx.user_id):
                self.agent.cancel(sid)

        try:
            with self.lock:
                if self.closed:
                    raise CancelledError
                self.active[sid] = tools
            remove = ctx.on_cancel(cancel)
            try:
                if ctx.is_cancelled():
                    raise CancelledError
                with self.track(sid, scene_id, ctx):
                    yield sid
            finally:
                remove()
        finally:
            tools.close()
            with self.lock:
                self.active.pop(sid, None)
            self.agent.close(sid)

    @contextmanager
    def track(self, sid, scene_id, ctx):
        log = current_log()
        if not log:
            yield
            return
        log.set_scene(scene_id, SceneState.RUNNING, sid)
        state = SceneState.FAILED
        try:
            yield
            state = SceneState.COMPLETED
        except CancelledError:
            state = SceneState.CANCELLED
            raise
        finally:
            if ctx.is_cancelled():
                state = SceneState.CANCELLED
            archive = self.agent.get_log(sid)
            archive["state"] = state.value
            for member in archive["agents"].values():
                member["can_message"] = False
            log.set_scene(scene_id, state, sid, archive=archive)

    def run_editor(self, sid, task):
        with ExitStack() as review:

            def event_received(event):
                if (
                    event.type != AgentEventType.SUBAGENT
                    or "finished" not in event.data
                ):
                    return
                if event.data["finished"]:
                    review.close()
                else:
                    review.enter_context(activity("scene-review"))

            return self.agent.run(sid, task, on_event=event_received)

    def generate_scene(
        self,
        scene: dict,
        context: dict,
        run_dir: Path,
        ctx: StepContext,
        *,
        roles: dict,
        max_rounds: int,
    ) -> tuple[str, list[dict]]:
        scene_id = scene["id"]
        directory = run_dir / "scenes" / scene_id
        component = component_context(Path(__file__).parent / "lecture_video")
        context["layout"] = component["api"]
        tools = SceneTools(
            ctx, directory, [context["environment_info"], component["version"]], roles
        )
        system = prompt("manim-generation", True)
        task = f"编辑镜头 {scene_id}．读取工作区文件，继续完成镜头并提交审阅．"
        review = {
            "role": REVIEW_ROLE,
            "sceneId": scene_id,
            "system": prompt("visual-review", True),
            "prompt": f"独立审阅镜头 {scene_id}，按指定格式返回 JSON．",
            "maxRounds": max_rounds,
            "targets": ["scene.py", "timing.md"],
            "sources": ["brief.md", "outline.md", "source.md"],
        }
        key = digest(
            [scene, context, component["version"], roles, system, task, review]
        )
        checkpoint = directory / "state.json"
        state = _cached(checkpoint)
        if state.get("input") != key:
            if directory.exists():
                shutil.rmtree(directory)
            state = {"input": key}
        workspace = scene_workspace(directory, scene, context)
        write(checkpoint, state)
        files = workspace.to_dict()
        revision, code, timing = tools.revision(files)
        saved = state.get("scene_review")
        if (
            saved
            and state.get("revision") == revision
            and not saved["stale"]
            and saved["report"]["route"] == "pass"
        ):
            try:
                cues, _ = _render(
                    directory / "renders" / revision,
                    code,
                    parse_timing(timing)["sections"],
                    tools.environment,
                    False,
                    ctx,
                    cancelled=tools.cancelled,
                )
            except ValueError:
                pass
            else:
                if log := current_log():
                    log.set_scene(scene_id, SceneState.CACHED)
                _warnings(cues, state["warnings"])
                return timing, cues
        if saved:
            task += "\n上次审阅仅供参考，须重新审阅．\n" + json.dumps(
                saved, ensure_ascii=False
            )
        with (
            self.session(tools, scene_id, workspace, system, review) as sid,
            activity("scene-edit"),
        ):
            result = self.run_editor(sid, task)
            if ctx.is_cancelled():
                raise CancelledError
            if result.error:
                raise RuntimeError(result.error)
            outcome = result.scene_review
            if not outcome:
                raise RuntimeError("镜头缺少审阅结果．")
            report = outcome["report"]
            route = report["route"]
            if not outcome["stale"] and route == "replan":
                raise ContentRepairNeeded(
                    json.dumps(report, sort_keys=True, ensure_ascii=False)
                )
            passed = not outcome["stale"] and route == "pass"
            if not passed and not outcome["exhausted"]:
                raise RuntimeError("镜头仍须审阅．")
            revision, _, timing = tools.revision(files)
            if not tools.final or tools.final[0] != revision:
                raise RuntimeError("成片与镜头文件不一致．")
            cues = tools.final[1]
            warnings = []
            if not passed:
                warnings.append("审阅轮数已用尽，当前镜头未通过审阅．")
            if not roles[REVIEW_ROLE]["supports_images"]:
                warnings.append("unsupported_vision")
            for cue, section in zip(
                cues, parse_timing(timing)["sections"], strict=True
            ):
                expected = section["seconds"]
                if abs(cue["end"] - cue["start"] - expected) > max(
                    0.2, expected * 0.05
                ):
                    warnings.append(
                        f"{section['id']} 的实际时长与分镜时长偏差超出范围．"
                    )
            _warnings(cues, warnings)
            write(
                checkpoint,
                {
                    "input": key,
                    "revision": revision,
                    "scene_review": outcome,
                    "warnings": warnings,
                },
            )
            return timing, cues


def _warnings(cues, warnings):
    for warning in warnings:
        if warning == "unsupported_vision":
            record(warning, "审阅模型不支持图像输入，未检查画面．")
        else:
            record("final", warning)
    if warnings:
        cues[0]["warnings"] = len(warnings)
