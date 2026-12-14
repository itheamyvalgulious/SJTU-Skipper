from concurrent.futures import CancelledError
from subprocess import CompletedProcess, TimeoutExpired
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from core.scheduler import StepOutcome
from plugins.manim.lecture_video import quality, scene
from plugins.manim.lecture_video.storage import write
from plugins.manim.log import GenerationLog, capture, scene_scope

PROGRAM = """from manim import Scene
from lecture_layout import setup

class GeneratedScene(Scene):
    def construct(self):
        setup(self, font="Noto Sans CJK SC")
        self.next_section("B01")
        self.wait(2)
        self.next_section("B02")
        self.wait(1)
"""


def review(result="PASS", route="NONE", issue="NONE"):
    return f"""# Visual Review
Verdict: {result}
Repair: {route}
VisualIssue: {issue}
## Findings
C01/B02 2.5s
## Limits
Sampled preview
"""


VISUAL = review("REVISE", "VISUAL", "OVERLAP")
CONTENT = review("REVISE", "CONTENT")


@pytest.fixture
def job(tmp_path, monkeypatch):
    board = {
        "id": "C01",
        "markdown": "## C01\nEvidence: L1",
        "beats": [
            {"id": "B01", "seconds": 2, "screen": "first"},
            {"id": "B02", "seconds": 1, "screen": "second"},
        ],
    }
    inputs = {
        "scene_md": board["markdown"],
        "relevant_source": "L1: x",
        "notation_context": "K01",
        "environment_info": {"fingerprint": "runtime-1"},
    }
    calls, renders, samples = [], [], []
    responses, failures = [], []
    durations = {"B01": 2.0, "B02": 1.0}

    def generate(stage, system, data, *, images=()):
        calls.append((stage, data, images))
        if responses:
            value = responses.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value
        return review() if stage == "visual-review" else PROGRAM

    def render(code, work, *, preview, timeout, cancelled):
        renders.append((preview, timeout))
        if failures:
            raise failures.pop(0)
        rows = []
        for beat in board["beats"]:
            name = beat["id"]
            rows.append({"name": name, "video": name + ".mp4"})
            write(work / "sections" / (name + ".mp4"), f"{preview}:{name}:{code}")
        write(work / "sections/GeneratedScene.json", rows)

    def process(command):
        path = command[command.index("-i") + 1]
        at = float(command[command.index("-ss") + 1])
        samples.append((path, at))
        return CompletedProcess(command, 0, stdout=f"{path}:{at}".encode())

    model = SimpleNamespace(
        generate=generate, identity={"reasoning": "low"}, supports_images=True
    )
    ctx = SimpleNamespace(
        is_cancelled=lambda: False,
        run_process=process,
        phase="manim",
        user_id="u",
        scope=SimpleNamespace(id="c"),
        observer=Mock(),
        report_outcome=Mock(),
    )
    monkeypatch.setattr(scene, "render_scene", render)
    monkeypatch.setattr(
        "plugins.manim.lecture_video.compose.duration",
        lambda path, *, ctx: durations[path.stem],
    )
    return SimpleNamespace(
        run=lambda: scene.generate_scene(board, inputs, model, tmp_path, ctx),
        model=model,
        ctx=ctx,
        inputs=inputs,
        calls=calls,
        renders=renders,
        samples=samples,
        responses=responses,
        failures=failures,
        durations=durations,
    )


def logged_run(job):
    log = GenerationLog(job.ctx, "run", Mock())
    with capture(log), scene_scope("C01"):
        cues = job.run()
    return cues, log.snapshot()["blocks"]


def test_cached_scene_has_no_model_or_render_work(job):
    _, initial = logged_run(job)
    observer = job.ctx.observer
    observer.manim_duration.reset_mock()
    _, resumed = logged_run(job)
    stages = ["manim-generation", "preview", "visual-review", "final"]
    assert observer.manim_cache.add.call_args_list == [
        call(1, {"sjtu_skipper.stage": stage, "sjtu_skipper.result": result})
        for result in ("miss", "hit")
        for stage in stages
    ]
    assert [b["name"] for b in initial] == ["code-check", "preview", "final"]
    assert [b["name"] for b in resumed if b["text"]] == stages
    assert all(b["kind"] == "activity" and b["scene_id"] == "C01" for b in resumed)
    assert [
        c.args[1]["sjtu_skipper.stage"]
        for c in observer.manim_duration.record.call_args_list
    ] == ["code-check"]
    assert len(job.calls) == len(job.renders) == 2


def test_render_retry_blocks(job):
    job.failures.append(TimeoutExpired("private-command", 300))
    _, blocks = logged_run(job)
    attempts = [b for b in blocks if b["name"] == "preview" and not b["text"]]
    assert [b["status"] for b in attempts] == ["failed", "completed"]
    assert attempts[0]["id"] != attempts[1]["id"]
    assert attempts[0]["error"] and not attempts[1]["error"]
    assert "private-command" not in attempts[0]["error"]
    spans = job.ctx.observer.scope.start_span.call_args_list
    assert [
        attrs["sjtu_skipper.attempt"]
        for span in spans
        if (attrs := span.kwargs["attributes"])["sjtu_skipper.stage"] == "preview"
    ] == [1, 2]
    job.ctx.report_outcome.assert_called_once_with(StepOutcome.RETRY, reason="timeout")
    assert job.ctx.observer.manim_cache.add.call_count == 4


def test_failed_section_check_marks_render_failed(job, monkeypatch):
    measure = scene.section_cues
    checks = Mock(side_effect=[ValueError(), None, None])

    def validate(*args, **kwargs):
        checks()
        return measure(*args, **kwargs)

    monkeypatch.setattr(scene, "section_cues", validate)
    _, blocks = logged_run(job)
    assert [b["status"] for b in blocks if b["name"] == "preview"] == [
        "failed",
        "completed",
    ]
    job.ctx.report_outcome.assert_called_once_with(StepOutcome.RETRY, reason="code")


def test_repair_and_warning_outcomes(job):
    job.responses.extend(["!", PROGRAM, VISUAL, PROGRAM + "# fixed", VISUAL])
    cues, blocks = logged_run(job)
    assert cues[0]["warnings"] == 1
    assert job.ctx.report_outcome.call_args_list == [
        call(StepOutcome.RETRY, reason="code"),
        call(StepOutcome.RETRY, reason="visual"),
        call(StepOutcome.WARNING, reason="review_incomplete"),
    ]
    assert [b["status"] for b in blocks if b["name"] == "code-check"] == [
        "failed",
        "completed",
        "completed",
    ]
    assert [b["name"] for b in blocks if b["text"]] == [
        "error-repair",
        "error-repair",
        "visual-review",
    ]


def test_actual_preview_frames_and_final_cues(job):
    cues = job.run()
    assert [cue["screen"] for cue in cues] == ["first", "second"]
    assert [cue["end"] for cue in cues] == [2.0, 3.0]
    assert all(cue["path"].read_text().startswith("False:") for cue in cues)
    assert [at for _, at in job.samples] == pytest.approx(
        [0.3, 1, 1.7, 1.94, 0.15, 0.5, 0.85, 0.97]
    )
    _, data, images = job.calls[-1]
    assert len(images) == 8
    assert "C01/B02 2.150s" in data["frames_with_timestamps"][4]
    assert all(cue.get("warnings", 0) == 0 for cue in cues)


def test_repairs_survive_interruptions_and_use_separate_limits(job):
    job.responses.extend(["!"] * 8 + [CancelledError()])
    with pytest.raises(CancelledError):
        job.run()
    job.responses.extend([PROGRAM, VISUAL, PROGRAM + "# fixed", VISUAL])
    assert job.run()[0]["warnings"] == 1
    assert job.run()[0]["warnings"] == 1
    repairs = [data for stage, data, _ in job.calls if stage == "error-repair"]
    assert [r["repair_attempt"] for r in repairs if r["stage"] == "CODE"] == [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        8,
    ]
    assert [r["review_feedback"] for r in repairs if r["stage"] == "VISUAL"] == [VISUAL]
    assert [p for p, _ in job.renders] == [True, True, False]


def test_invalid_output_never_drops_a_scene_or_resets_the_limit(job):
    job.failures.extend(ValueError("Missing section") for _ in range(10))
    for _ in range(2):
        with pytest.raises(scene.ExecutionRecoveryExhausted):
            job.run()
    assert [stage for stage, _, _ in job.calls] == ["manim-generation"] + [
        "error-repair"
    ] * 8


def test_timeout_retries_only_the_same_render(job):
    job.failures.extend([TimeoutExpired("manim", 300), TimeoutExpired("manim", 900)])
    with pytest.raises(TimeoutExpired):
        job.run()
    job.run()
    assert job.renders == [(True, 300), (True, 900), (True, 300), (False, 300)]
    assert [stage for stage, _, _ in job.calls] == ["manim-generation", "visual-review"]


def test_content_feedback_returns_to_planner_even_on_resume(job):
    job.responses.extend([PROGRAM, CONTENT])
    for _ in range(2):
        with pytest.raises(quality.ContentRepairNeeded) as caught:
            job.run()
        assert str(caught.value) == CONTENT
    assert job.renders == [(True, 300)]
    assert [stage for stage, _, _ in job.calls] == ["manim-generation", "visual-review"]


@pytest.mark.parametrize(
    "response",
    [
        review("BLOCKED"),
        review("REVISE"),
        review("REVISE", "VISUAL", "NONE"),
        review("REVISE", "VISUAL", "ALIGNMENT"),
        RuntimeError("Review unavailable"),
    ],
)
def test_unresolved_reviews_never_authorize_repairs(job, response):
    job.responses.extend([PROGRAM, response])
    cues = job.run()
    assert [cue.get("warnings", 0) for cue in cues] == [1, 0]
    assert [stage for stage, _, _ in job.calls] == ["manim-generation", "visual-review"]


def test_text_model_and_duration_warnings_count_once(job):
    job.model.supports_images = False
    job.durations["B02"] = 2.0
    cues, blocks = logged_run(job)
    job.ctx.report_outcome.assert_called_once_with(
        StepOutcome.SKIP, reason="unsupported_vision"
    )
    assert [b["name"] for b in blocks if b["text"]] == ["visual-review", "final"]
    assert job.ctx.observer.manim_cache.add.call_count == 3
    assert [cue.get("warnings", 0) for cue in cues] == [2, 0]
    assert cues[-1]["end"] == 4.0
    assert not job.samples
    assert [stage for stage, _, _ in job.calls] == ["manim-generation"]


def test_cancelled_sampling_is_not_a_warning(job):
    def cancel(command):
        raise CancelledError

    job.ctx.run_process = cancel
    with pytest.raises(CancelledError):
        job.run()
    assert job.renders == [(True, 300)]


def test_resume_rebuilds_only_damaged_final_media(job):
    first = job.run()
    path = first[1]["path"]
    expected = path.read_bytes()
    path.write_bytes(b"changed")
    assert job.run()[1]["path"].read_bytes() == expected
    assert job.renders == [(True, 300), (False, 300), (False, 300)]
    assert [stage for stage, _, _ in job.calls] == ["manim-generation", "visual-review"]


def test_review_depends_on_evidence_model_environment_and_policy(job, monkeypatch):
    job.run()
    job.run()
    job.inputs["relevant_source"] = "L1: y"
    job.run()
    job.model.identity["reasoning"] = "high"
    job.run()
    job.inputs["environment_info"]["fingerprint"] = "runtime-2"
    job.run()
    original = scene.pipeline.prompt
    monkeypatch.setattr(
        scene.pipeline,
        "prompt",
        lambda skill, visual=False: (
            original(skill, visual) + (" updated" if skill == "visual-review" else "")
        ),
    )
    job.run()
    assert [stage for stage, _, _ in job.calls] == [
        "manim-generation",
        "visual-review",
    ] * 4 + ["visual-review"]
    assert [preview for preview, _ in job.renders] == [True, False] * 2


def test_failed_final_repair_rechecks_new_program_before_delivery(job):
    def fail_final_once(code, work, *, preview, **options):
        if not preview and code == PROGRAM:
            raise ValueError("Invalid final section")
        original(code, work, preview=preview, **options)

    original = scene.render_scene
    job.responses.extend([PROGRAM, review(), PROGRAM + "# replacement", CONTENT])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scene, "render_scene", fail_final_once)
        with pytest.raises(quality.ContentRepairNeeded):
            job.run()
    assert job.calls[2][1]["stage"] == "CODE"
    assert job.calls[3][1]["original_code"].endswith("# replacement\n")


def test_cancelled_visual_repair_resumes_from_preview_feedback(job):
    job.responses.extend([PROGRAM, VISUAL, CancelledError()])
    with pytest.raises(CancelledError):
        job.run()
    job.responses.extend([PROGRAM + "# repaired", review()])
    cues = job.run()
    assert all("# repaired" in cue["path"].read_text() for cue in cues)
    assert job.calls[3][1]["review_feedback"] == VISUAL
    assert job.calls[3][1]["repair_attempt"] == 1
    assert [p for p, _ in job.renders] == [True, True, False]
