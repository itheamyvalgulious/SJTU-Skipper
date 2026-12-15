"""Plan one concise video. Only validated stages replace their checkpoints."""

import json
import re
from collections.abc import Callable
from pathlib import Path

from core.scheduler import StepOutcome

from ..log import cache, record, report
from ..model import VideoModel
from . import contracts
from .context import scene_context
from .ingest import numbered
from .storage import digest, read, write

_PROJECT = Path(__file__).resolve().parent
_CONTENT_REVISIONS = 3


class ContentRepairNeeded(RuntimeError):
    """The planner must correct the storyboard."""


def prompt(skill: str, visual: bool = False) -> str:
    names = ["common", skill]
    if visual:
        names.append("visual-style")
    parts = [
        re.sub(
            r"\A---\r?\n.*?\r?\n---\r?\n",
            "",
            read(_PROJECT / "skills" / name / "SKILL.md"),
            count=1,
            flags=re.DOTALL,
        )
        for name in names
    ]
    plan_rules, marker, scene_rules = read(_PROJECT / "contracts.md").partition(
        "## Manim scene"
    )
    parts.append(
        marker + scene_rules
        if skill in ("manim-generation", "visual-review")
        else plan_rules
    )
    return "\n\n".join(parts)


def scene_inputs(source: str, outline: dict, scene: dict) -> dict:
    markdown = scene["markdown"]
    lines = source.splitlines()
    front = markdown.split("\n### ", 1)[0]
    ranges = contracts.evidence(contracts.field(front, "Evidence"), len(lines))
    selected = {i for start, end in ranges for i in range(start, end + 1)}
    return {
        "notation_context": scene_context(outline["markdown"], markdown),
        "relevant_source": numbered(lines, selected),
        "scene_md": markdown,
    }


def _cached(path: Path) -> dict:
    try:
        entry = json.loads(read(path))
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(entry, dict) or not isinstance(entry.get("text"), str):
        return {}
    if digest(entry["text"]) != entry.get("hash"):
        return {}
    return entry


def _artifact[T](
    directory: Path,
    model: VideoModel,
    skill: str,
    data: dict,
    validate: Callable[[str], T],
    *,
    previous: str = "",
    visual: bool = False,
) -> tuple[str, T]:
    path = directory / f"{skill}.json"
    system = prompt(skill, visual)
    cached = _cached(path)
    key = digest([model.identity, skill, system, data, previous])
    if cached.get("key") == key and (
        not cached.get("repair") or cached["repair"] == digest(prompt("format-repair"))
    ):
        try:
            parsed = validate(cached["text"])
        except contracts.ContractError:
            pass
        else:
            cache(skill, True)
            record(skill, "复用已检查的结果．")
            return cached["text"], parsed
    cache(skill, False)

    # The old draft is needed only until its replacement passes validation.
    if previous and previous == cached.get("hash"):
        field = "outline_md" if skill == "course-understanding" else "storyboard_md"
        data = {**data, field: cached["text"]}
    text = model.generate(skill, system, data)
    attempts = 0
    repair = ""
    while True:
        try:
            parsed = validate(text)
        except contracts.ContractError as exc:
            if attempts == 2:
                raise
            attempts += 1
            repair = repair or prompt("format-repair")
            report(StepOutcome.RETRY, "format")
            record("format-repair", f"格式检查未通过，开始第 {attempts} 次修订．")
            text = model.generate(
                "format-repair",
                repair,
                {
                    "artifact_type": skill,
                    "original_md": text,
                    "contract_errors": str(exc),
                },
            )
            if text.startswith("BLOCKED:"):
                raise contracts.ContractError(text) from exc
        else:
            entry = {"key": key, "hash": digest(text), "text": text}
            if repair:
                entry["repair"] = digest(repair)
            write(path, entry)
            return text, parsed


def plan(
    source: str, model: VideoModel, run_dir: Path, *, feedback: str = ""
) -> tuple[dict, dict]:
    lines = source.splitlines()
    context = {
        "source_id": digest(source.encode()),
        "source_text_numbered": numbered(lines),
        "lecture_title": next((s[2:].strip() for s in lines if s.startswith("# ")), ""),
    }
    directory = run_dir / "plan"
    checkpoint = directory / "revisions.json"
    state = json.loads(read(checkpoint)) if checkpoint.exists() else {}
    director = digest(prompt("concise-director", visual=True))
    if (
        state.get("source_id") != context["source_id"]
        or state.get("director") != director
    ):
        state = {"source_id": context["source_id"], "director": director, "reviews": []}
    reviews = state["reviews"]
    while True:
        inputs = context
        if reviews:
            inputs = dict(
                context,
                review_md="\n\n".join(reviews),
                repair_requirements=read(_PROJECT / "prompts/content-repair.md"),
            )
        outline_md, course = _artifact(
            directory,
            model,
            "course-understanding",
            inputs,
            lambda text: contracts.outline(text, len(lines)),
            previous=state.get("outline", ""),
        )
        storyboard_md, board = _artifact(
            directory,
            model,
            "concise-director",
            dict(inputs, outline_md=outline_md, target_seconds=240),
            lambda text, course=course: contracts.storyboard(text, len(lines), course),
            previous=state.get("storyboard", ""),
            visual=True,
        )
        review, verdict = _artifact(
            directory,
            model,
            "content-review",
            dict(
                context,
                outline_md=outline_md,
                storyboard_md=storyboard_md,
                coverage={
                    k: v for k, v in board.items() if k not in ("scenes", "markdown")
                },
                previous_reviews=reviews,
            ),
            contracts.review,
        )
        if verdict == "PASS":
            if not feedback or feedback in reviews:
                return course, board
            review = feedback
        if len(reviews) >= _CONTENT_REVISIONS:
            raise RuntimeError("内容已修订 3 次，仍未通过审核．请检查讲义或更换模型．")
        # Reserve one round before either rewrite. A restart reuses this feedback
        # and any stage that already completed for this round.
        reviews = [*reviews, review]
        state.update(
            reviews=reviews,
            outline=digest(outline_md),
            storyboard=digest(storyboard_md),
        )
        write(checkpoint, state)
        report(StepOutcome.RETRY, "content")
        record("content-revision", f"开始第 {len(reviews)} 次内容修订．")
