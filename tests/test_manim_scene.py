from concurrent.futures import CancelledError
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from plugins.manim.agents import SceneAgents
from plugins.manim.lecture_video import contracts, scene
from plugins.manim.lecture_video.pipeline import ContentRepairNeeded
from plugins.manim.lecture_video.storage import write
from plugins.manim.log import GenerationLog, capture
from plugins.manim.model import EDITOR_ROLE, REVIEW_ROLE
from tests.test_manim_render import _SCENE
from tests.test_manim_tools import TIMING


@pytest.fixture
def job(tmp_path, monkeypatch):
    agent = Mock()
    owner = SceneAgents(agent, None)
    ctx = Mock(
        class_id="a",
        user_id="u",
        phase="manim",
        step_id="generate",
        is_cancelled=Mock(return_value=False),
    )
    context = {
        "environment_info": {},
        "neighbors": [],
        "notation_context": "K01",
        "relevant_source": "L1",
    }
    item = dict(
        id="C01", markdown="## C01\n" + TIMING, **contracts.parse_timing(TIMING)
    )
    roles = {
        EDITOR_ROLE: {"supports_images": True},
        REVIEW_ROLE: {"supports_images": True},
    }
    job = SimpleNamespace(
        ctx=ctx,
        agent=agent,
        owner=owner,
        context=context,
        roles=roles,
        route="pass",
        stale=False,
        exhausted=False,
        failures=[],
        renders=[],
        history=[],
        interrupt=False,
    )

    def create(**args):
        job.workspace = args["workspace"]
        job.history.append(job.workspace.text("scene.py"))
        return SimpleNamespace(id="session")

    def run(sid, task, **kwargs):
        tools = owner.lookup(sid)
        job.workspace.write("scene.py", _SCENE)
        if job.interrupt:
            raise InterruptedError
        if job.route != "replan" or job.stale:
            call = {"workspace": job.workspace.to_dict(), "parameters": {}}
            result = tools.render(call)
            if not result["details"]["ok"]:
                job.retry = result["details"]["code"]
                assert tools.render(call)["details"]["ok"]
            if tools.verify(call):
                job.retry = "final"
                assert tools.verify(call) is None
        return SimpleNamespace(
            error=None,
            scene_review={
                "round": 1,
                "report": {"scene_id": "C01", "route": job.route},
                "stale": job.stale,
                "exhausted": job.exhausted,
            },
        )

    def render(code, work, *, preview, timeout, cancelled):
        job.renders.append((preview, timeout))
        if job.failures:
            error = job.failures.pop(0)
            if error:
                raise error
        rows = []
        for name in ("S01", "S02"):
            rows.append({"name": name, "video": name + ".mp4"})
            write(work / "sections" / (name + ".mp4"), code)
        write(work / "sections/GeneratedScene.json", rows)

    agent.create_session.side_effect = create
    agent.run.side_effect = run
    agent.get_log.return_value = {"agents": {}}
    monkeypatch.setattr(scene, "render_scene", render)
    monkeypatch.setattr(
        "plugins.manim.lecture_video.compose.probe",
        lambda path, *, ctx: (1.0, 160, 90, "10/1", "1/10240"),
    )
    job.run = lambda: owner.generate_scene(
        item, context.copy(), tmp_path, ctx, roles=roles, max_rounds=3
    )
    return job


def test_resume(job):
    job.interrupt = True
    with pytest.raises(InterruptedError):
        job.run()
    assert not job.owner.active
    job.agent.close.assert_called_once_with("session")
    job.interrupt = False
    timing, cues = job.run()
    assert job.history == ["", _SCENE]
    assert [c["screen"] for c in cues] == ["A", "B"]
    assert job.run() == (timing, cues)
    assert len(job.renders) == 2
    cues[1]["path"].unlink()
    assert job.run() == (timing, cues)
    assert job.renders[-1] == (False, 300)
    assert job.agent.run.call_count == 2
    job.context["relevant_source"] = "L2"
    job.run()
    assert job.history == ["", _SCENE, ""]


def test_routes(job):
    job.route = "replan"
    with pytest.raises(ContentRepairNeeded):
        job.run()
    assert not job.renders
    job.stale = True
    with pytest.raises(RuntimeError):
        job.run()
    job.exhausted = True
    job.roles[REVIEW_ROLE]["supports_images"] = False
    for _ in range(2):
        _, cues = job.run()
        assert cues[0]["warnings"] == 2
    assert job.agent.run.call_count == 4


@pytest.mark.parametrize(
    "failures,code",
    [
        ([ValueError()], "render_failed"),
        ([None, ValueError()], "final"),
        ([TimeoutExpired("cmd", 300), TimeoutExpired("cmd", 900)], "timeout"),
    ],
)
def test_repair(job, failures, code):
    job.failures = failures
    log = GenerationLog(job.ctx, "run", Mock())
    with capture(log):
        job.run()
    assert job.retry == code
    if code == "timeout":
        assert job.renders[:2] == [(True, 300), (True, 900)]
    assert job.agent.run.call_count == 1
    assert any(b["status"] == "failed" for b in log.snapshot()["blocks"])


def test_cancel(job):
    job.failures = [CancelledError()]
    with pytest.raises(CancelledError):
        job.run()
    assert not job.owner.active
    job.agent.close.assert_called_once_with("session")
