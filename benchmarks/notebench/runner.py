"""Case loader, evaluation orchestrator, and CLI runner for Skipper-NoteBench."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

from .judges import JudgeClient, evaluate_l1, evaluate_l2_pairwise
from .l0_static import evaluate_l0
from .schema import (
    CaseEvaluationResult,
    GroundTruthChecklist,
    NoteBenchCase,
    NoteTriplet,
)

CASES_DIR = Path(__file__).with_name("cases")


def _read_triplet(directory: Path) -> NoteTriplet | None:
    if not directory.is_dir():
        return None
    k = directory / "note_knowledge.md"
    g = directory / "note_gossip.md"
    n = directory / "note_notice.md"
    if not k.is_file():
        return None
    return NoteTriplet(
        knowledge=k.read_text(encoding="utf-8"),
        gossip=g.read_text(encoding="utf-8")
        if g.is_file()
        else "# 完整笔记：闲话与分享\n",
        notice=n.read_text(encoding="utf-8") if n.is_file() else "# 完整笔记：通知\n",
    )


def load_case(case_dir: Path) -> NoteBenchCase:
    meta = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    source = (case_dir / "lecture_source.md").read_text(encoding="utf-8")
    checklist = GroundTruthChecklist.from_dict(
        json.loads((case_dir / "checklist.json").read_text(encoding="utf-8"))
    )
    learning_path = case_dir / "mock_learning.json"
    mock_learning = (
        tuple(json.loads(learning_path.read_text(encoding="utf-8")))
        if learning_path.is_file()
        else ()
    )
    baseline = _read_triplet(case_dir / "baseline")
    return NoteBenchCase(
        case_id=str(meta["case_id"]),
        course_name=str(meta["course_name"]),
        lecture_source=source,
        checklist=checklist,
        mock_learning=mock_learning,
        supplement_level=str(meta.get("supplement_level", "none")),
        generation_mode=str(meta.get("generation_mode", "default")),
        baseline=baseline,
    )


def load_builtin_cases() -> list[NoteBenchCase]:
    if not CASES_DIR.is_dir():
        return []
    return [
        load_case(path)
        for path in sorted(CASES_DIR.iterdir())
        if path.is_dir() and (path / "case.json").is_file()
    ]


def evaluate_case(
    case: NoteBenchCase,
    candidate: NoteTriplet,
    *,
    complete_fn: Callable[[list[dict[str, str]]], str] | None = None,
    run_arena: bool = True,
) -> CaseEvaluationResult:
    """Run L0 static gate + optional L1 AKU judge + optional L2 arena judge."""
    l0 = evaluate_l0(candidate, supplement_level=case.supplement_level)
    l1 = evaluate_l1(case, candidate, complete_fn) if complete_fn is not None else None
    l2 = (
        evaluate_l2_pairwise(case, candidate, case.baseline, complete_fn)
        if complete_fn is not None and run_arena and case.baseline is not None
        else None
    )

    if l1 is None:
        overall = l0.score
    elif l2 is None:
        overall = 0.30 * l0.score + 0.70 * l1.score
    else:
        arena_bonus = (
            1.0 if l2.winner == "candidate" else (0.5 if l2.winner == "tie" else 0.0)
        )
        overall = 0.25 * l0.score + 0.60 * l1.score + 0.15 * arena_bonus

    return CaseEvaluationResult(
        case_id=case.case_id,
        overall_score=round(overall, 4),
        l0=l0,
        l1=l1,
        l2=l2,
    )


def compare_runs(
    candidate: Path,
    baseline: Path,
    *,
    generation_mode: str,
    supplement_level: str,
    complete_fn: Callable[[list[dict[str, str]]], str],
) -> dict:
    source = (candidate / "lecture_source.md").read_text(encoding="utf-8")
    if not source.strip() or source != (baseline / "lecture_source.md").read_text(
        encoding="utf-8"
    ):
        raise ValueError("Both runs must use the same nonempty lecture source.")

    def published(path: Path) -> NoteTriplet:
        return NoteTriplet(
            **{
                kind: (path / f"note_{kind}.md").read_text(encoding="utf-8")
                for kind in ("knowledge", "gossip", "notice")
            }
        )

    left, right = published(candidate), published(baseline)
    case = NoteBenchCase(
        case_id=candidate.name,
        course_name="同课次对照",
        lecture_source=source,
        generation_mode=generation_mode,
        supplement_level=supplement_level,
        checklist=GroundTruthChecklist(core_units=()),
    )
    checks = {
        side: evaluate_l0(notes, supplement_level=supplement_level)
        for side, notes in (("candidate", left), ("baseline", right))
    }
    arena = evaluate_l2_pairwise(case, left, right, complete_fn)
    return {
        "candidate": str(candidate),
        "baseline": str(baseline),
        "generation_mode": generation_mode,
        "supplement_level": supplement_level,
        "l0": {side: report.to_dict() for side, report in checks.items()},
        "l2": arena.to_dict(),
        "passed": checks["candidate"].passed and arena.winner == "candidate",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare published notes from two runs of the same lecture."
    )
    parser.add_argument(
        "--pair",
        nargs=2,
        action="append",
        required=True,
        type=Path,
        metavar=("CANDIDATE_NOTE_DIR", "BASELINE_NOTE_DIR"),
    )
    parser.add_argument(
        "--generation-mode", required=True, choices=("default", "abstract")
    )
    parser.add_argument(
        "--supplement-level", required=True, choices=("none", "extend", "full")
    )
    parser.add_argument(
        "--base-url",
        required=True,
        help="Judge endpoint. It receives the lecture source and both sets of notes.",
    )
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--model", required=True, help="Independent judge model ID")
    args = parser.parse_args(argv)
    judge = JudgeClient(base_url=args.base_url, api_key=args.api_key, model=args.model)
    try:
        reports = [
            compare_runs(
                candidate,
                baseline,
                generation_mode=args.generation_mode,
                supplement_level=args.supplement_level,
                complete_fn=judge.complete,
            )
            for candidate, baseline in args.pair
        ]
        print(
            json.dumps(
                {"judge": args.model, "reports": reports}, ensure_ascii=False, indent=2
            )
        )
        return 0 if all(report["passed"] for report in reports) else 1
    finally:
        judge.close()


if __name__ == "__main__":
    raise SystemExit(main())
