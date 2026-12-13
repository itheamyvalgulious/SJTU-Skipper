import json
from pathlib import Path

import pytest

from integrations.manim.lecture_video import contracts, render
from integrations.manim.lecture_video.context import scene_context
from integrations.manim.lecture_video.llm import Settings
from integrations.manim.lecture_video.mock import reply
from integrations.manim.lecture_video.pipeline import Pipeline
from integrations.manim.lecture_video.quality import verdict
from integrations.manim.lecture_video.storage import digest, write


def test_scene_dependencies_exclude_unrelated_changes_and_reject_missing_nodes():
    outline = """# Course Outline
## Lecture
A
## K01
Dependencies: external: x, y
## K02
Dependencies: K01
## K03
Dependencies: none
## K04
Dependencies: K02
"""
    scene = "Knowledge: K04"
    context = scene_context(outline, scene)
    assert list(dict(contracts.blocks(context, 2))) == ["Lecture", "K01", "K02", "K04"]
    assert scene_context(outline.replace("none", "K01"), scene) == context
    with pytest.raises(contracts.ContractError):
        scene_context(outline.replace("Dependencies: K01", "Dependencies: K05"), scene)


@pytest.mark.parametrize("field", ["", "Overlap: YES", "VisualIssue: LOCALIZED"])
def test_findings_alone_cannot_authorize_a_visual_repair(field):
    review = """# Visual Review
Verdict: REVISE
Repair: VISUAL
{}
## Findings
- [P1] C01/B01 1.5s | x | y | z
## Limits
1/4
"""
    with pytest.raises(contracts.ContractError):
        verdict(review.format(field))
    assert verdict(review.format("VisualIssue: OVERLAP")) == ("REVISE", "VISUAL")


def test_execution_limit_survives_resume_without_spending_visual_budget(
    tmp_path, monkeypatch
):
    source = tmp_path / "source.md"
    write(source, "x")
    settings = Settings(budget_policy="delivery", max_execution_repairs=1)
    project = Path(render.__file__).parent
    requests = []

    def transport(payload, *, timeout):
        requests.append(json.loads(payload["messages"][1]["content"]))
        # Both generation and repair fail preflight, before sandbox execution.
        choice = {"finish_reason": "stop", "message": {"content": "!"}}
        return {"choices": [choice]}

    monkeypatch.setattr(
        render, "renderer_environment", lambda project: {"backend": "wsl"}
    )
    pipeline = Pipeline.create(source, tmp_path, settings, project, transport=transport)
    outline = reply("course-understanding", {})
    board = reply("concise-director", {"variant": "concise"})
    write(pipeline.run / "outline.md", outline)
    write(pipeline.run / "concise/storyboard.md", board)
    pipeline.manifest.update(
        status="planned",
        approved_outline=digest(outline.encode()),
        approved_hashes={"concise": digest(board.encode())},
        scenes={"concise/C01": {"repair_limits": {"other": {"used": 1}}}},
    )
    with pytest.raises(render.ExecutionRecoveryExhausted):
        render.generate_scene(pipeline, "concise", "C01")
    resumed = Pipeline(pipeline.run, settings, project, transport=transport)
    with pytest.raises(render.ExecutionRecoveryExhausted):
        render.generate_scene(resumed, "concise", "C01")
    assert [request.get("stage") for request in requests] == [None, "CODE"]
    assert resumed.manifest["scenes"]["concise/C01"]["quality_repairs_used"] == 0
