from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

PRACTICE_NAME = "practice.json"
QUESTION_MARKER = "<!-- teaching-question -->\n"


@dataclass(frozen=True, slots=True)
class Step:
    topic: str
    question: str
    hints: tuple[str, ...]
    answer: str


def parse_steps(text: str) -> list[Step]:
    def required(value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        return value.strip()

    try:
        rows = json.loads(text)
        if not isinstance(rows, list) or not rows:
            raise ValueError
        steps = []
        for row in rows:
            hints = row["hints"]
            if not isinstance(hints, list) or not hints:
                raise ValueError
            steps.append(
                Step(
                    required(row["topic"]),
                    required(row["question"]),
                    tuple(map(required, hints)),
                    required(row["answer"]),
                )
            )
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("分步练习格式有误．请重新开始练习．") from exc
    return steps


class Verdict(StrEnum):
    CORRECT = "correct"
    PARTIAL = "partial"
    INCORRECT = "incorrect"
    QUESTION = "question"


@dataclass(frozen=True, slots=True)
class Progress:
    step: int = 0
    hint: int = 0
    paused: bool = False


@dataclass(frozen=True, slots=True)
class TeachingTurn:
    progress: Progress | None
    question: str = ""
    prerequisite: bool = False
    index: int = -1

    @staticmethod
    def from_messages(messages: list[dict[str, Any]]) -> TeachingTurn:
        question = ""
        prerequisite = False
        latest = -1
        for index in range(len(messages) - 1, -1, -1):
            row = messages[index]
            if row["role"] != "assistant":
                continue
            data = row.get("data", {})
            if latest < 0:
                latest = index
                question = data.get("question", "")
                prerequisite = data.get("prerequisite", False)
            if "practice" in data:
                return TeachingTurn(
                    Progress(**data["practice"]), question, prerequisite, latest
                )
        return TeachingTurn(None, question, prerequisite, latest)


def split_question(text: str) -> tuple[str, str]:
    if text.startswith(QUESTION_MARKER):
        return "", text.removeprefix(QUESTION_MARKER).strip()
    body, marker, question = text.rpartition("\n\n" + QUESTION_MARKER)
    return (body.rstrip(), question.strip()) if marker else (text, "")


def assessment_input(step: Step, reply: str) -> str:
    return json.dumps(
        {
            "question": step.question,
            "reference_answer": step.answer,
            "student_reply": reply,
        },
        ensure_ascii=False,
    )
