from unittest.mock import Mock, call

import pytest

from core.scheduler import StepOutcome
from plugins.manim.lecture_video import contracts
from plugins.manim.lecture_video.context import scene_context
from plugins.manim.lecture_video.pipeline import plan, scene_inputs
from plugins.manim.lecture_video.quality import verdict
from plugins.manim.log import GenerationLog, capture

SOURCE = "# Lecture\nA\nB\nC"
OUTLINE = """# Course Outline
## Lecture
MOCK：离线契约夹具，不是讲义分析．
## Narrative
验证数据流，不能用于教学．
## K01
Priority: core
Role: fixture
Evidence: L1-L1
Dependencies: none
### Statement
MOCK，仅验证字段．
### Visual opportunity
未设计真实动画．
### Caveats
语义、数学及覆盖均未审核．
## Coverage and uncertainty
未分析课程内容．
"""
BOARD = """# Storyboard
Variant: concise
Title: MOCK 契约夹具
TargetSeconds: 240
""" + "".join(
    f"""## C{i:02d}
Title: MOCK {i}
Knowledge: K01
Evidence: L1-L1
Duration: 40
### Objective
仅检查流程．
### Math
未验证．
### Visual
未生成教学设计．
### Beats
#### B01
Seconds: 40
Screen: MOCK 不可作为教学成果
Narration: 离线测试数据．
Action: 仅验证契约．
### Preconditions and caveats
真实内容需在线规划、数学审核与人工抽查．
"""
    for i in range(1, 7)
)
PASS = """# Review
Verdict: PASS
## Findings
无
## Coverage
K01
## Notes
MOCK
"""
REVISE = PASS.replace("PASS", "REVISE").replace("无", "[P1] C01/B01")


def model(*responses):
    return Mock(identity={"model": "fixture"}, generate=Mock(side_effect=responses))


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


def test_scene_inputs_keep_original_line_numbers_and_only_declared_evidence(tmp_path):
    board = BOARD.replace("L1-L1", "L4, L2-L3, L2", 1)
    outline, parsed = plan(SOURCE, model(OUTLINE, board, PASS), tmp_path)
    first, second = parsed["scenes"][:2]
    inputs = scene_inputs(SOURCE, outline, first)
    assert inputs["scene_md"].startswith("## C01\n")
    assert "## C02" not in inputs["scene_md"]
    assert "## K01" in inputs["notation_context"]
    assert inputs["relevant_source"] == "L2: A\nL3: B\nL4: C"
    assert scene_inputs(SOURCE, outline, second)["relevant_source"] == "L1: # Lecture"


@pytest.mark.parametrize(
    ("original", "invalid"),
    [
        ("Variant: concise", "Variant: other"),
        ("TargetSeconds: 240", "TargetSeconds: 301"),
        ("## C01", "## X01"),
        ("Knowledge: K01", "Knowledge: K02"),
        ("Evidence: L1-L1", "Evidence: L1-L5"),
        ("Seconds: 40", "Seconds: 39"),
        ("#### B01", "#### B02"),
        ("### Preconditions and caveats", "### Other"),
    ],
)
def test_invalid_storyboard(original, invalid):
    with pytest.raises(contracts.ContractError):
        contracts.storyboard(
            BOARD.replace(original, invalid, 1), 4, contracts.outline(OUTLINE, 4)
        )


def test_format_repair_is_validated_and_reused(tmp_path):
    client = model(OUTLINE, BOARD.replace("K01", "K02"), BOARD, PASS)
    _, board = plan(SOURCE, client, tmp_path)
    assert board["core_coverage"] == 1
    assert plan(SOURCE, model(), tmp_path)[1] == board
    with pytest.raises(contracts.ContractError):
        plan(
            SOURCE,
            model(OUTLINE, "bad", "bad", "bad", BOARD, PASS),
            tmp_path / "invalid",
        )
    with pytest.raises(contracts.ContractError):
        plan(SOURCE, model("bad", "BLOCKED: missing evidence"), tmp_path / "blocked")


def test_plan_repair_and_reuse(tmp_path):
    ctx = Mock(phase="manim", is_cancelled=Mock(return_value=False))
    log = GenerationLog(ctx, "first", Mock())
    client = model(OUTLINE, "!", BOARD, REVISE, OUTLINE, BOARD, PASS)
    with capture(log):
        plan(SOURCE, client, tmp_path)
    assert ctx.report_outcome.call_args_list == [
        call(StepOutcome.RETRY, reason="format"),
        call(StepOutcome.RETRY, reason="content"),
    ]
    assert [b["name"] for b in log.snapshot()["blocks"]] == [
        "format-repair",
        "content-revision",
    ]
    ctx.observer.manim_cache.reset_mock()
    resumed = GenerationLog(ctx, "second", Mock())
    with capture(resumed):
        plan(SOURCE, model(), tmp_path)
    stages = ["course-understanding", "concise-director", "content-review"]
    blocks = resumed.snapshot()["blocks"]
    assert [b["name"] for b in blocks] == stages
    assert all(b["kind"] == "activity" and b["status"] == "completed" for b in blocks)
    assert ctx.observer.manim_cache.add.call_args_list == [
        call(1, {"sjtu_skipper.stage": stage, "sjtu_skipper.result": "hit"})
        for stage in stages
    ]
    assert ctx.report_outcome.call_count == 2


def test_review_rejects_contradictory_pass():
    with pytest.raises(contracts.ContractError):
        contracts.review(REVISE.replace("REVISE", "PASS"))


def test_interrupted_revision_resumes_once_with_or_without_replayed_feedback(tmp_path):
    updated = OUTLINE.replace("fixture", "updated")
    revised = BOARD.replace("MOCK 1", "updated")
    plan(SOURCE, model(OUTLINE, BOARD, PASS), tmp_path)
    with pytest.raises(InterruptedError):
        plan(SOURCE, model(updated, InterruptedError), tmp_path, feedback="C01/B01")
    client = model(revised, PASS)
    result = plan(SOURCE, client, tmp_path)
    assert result[0]["markdown"] == updated
    assert "updated" in result[1]["scenes"][0]["markdown"]
    assert plan(SOURCE, model(), tmp_path, feedback="C01/B01") == result
    assert plan(SOURCE, model(), tmp_path) == result


def test_review_and_scene_feedback_share_three_revisions_across_resume(tmp_path):
    plan(SOURCE, model(OUTLINE, BOARD, REVISE, OUTLINE, BOARD, PASS), tmp_path)
    for feedback in ("C01", "C02"):
        plan(SOURCE, model(OUTLINE, BOARD, PASS), tmp_path, feedback=feedback)
    with pytest.raises(RuntimeError):
        plan(SOURCE, model(), tmp_path, feedback="C03")
    with pytest.raises(RuntimeError):
        plan(SOURCE, model(), tmp_path, feedback="C03")


def test_failed_content_review_never_publishes_a_rejected_plan(tmp_path):
    client = model(*([OUTLINE, BOARD, REVISE] * 4))
    with pytest.raises(RuntimeError):
        plan(SOURCE, client, tmp_path)
    with pytest.raises(RuntimeError):
        plan(SOURCE, model(), tmp_path)


def test_damaged_board_reuses_outline_but_reviews_changed_scenes(tmp_path):
    plan(SOURCE, model(OUTLINE, BOARD, PASS), tmp_path)
    (tmp_path / "plan" / "concise-director.json").write_bytes(b"{")
    changed = BOARD.replace("MOCK 1", "replacement")
    with pytest.raises(InterruptedError):
        plan(SOURCE, model(changed, InterruptedError), tmp_path)
    _, board = plan(SOURCE, model(PASS), tmp_path)
    assert "replacement" in board["scenes"][0]["markdown"]


def test_changed_model_or_source_invalidates_review(tmp_path):
    plan(SOURCE, model(OUTLINE, BOARD, PASS), tmp_path)
    changed = model(OUTLINE, BOARD, InterruptedError)
    changed.identity["reasoning"] = "high"
    with pytest.raises(InterruptedError):
        plan(SOURCE, changed, tmp_path)
    with pytest.raises(InterruptedError):
        plan(SOURCE + "\nD", model(InterruptedError), tmp_path)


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
