"""Shared experiment keys, validation and paired comparisons."""

import csv
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).parent
COURSES = {"algorithms": "算法设计与分析", "complex": "复分析", "physics": "大学物理"}
LESSONS = tuple(f"{course}_{i:02}" for course in COURSES for i in range(1, 5))
METHODS = {"archive": "Skipper 归档正式笔记", "direct": "课堂直出", "outline": "大纲直出"}
SUBSET = tuple(f"{course}_01" for course in COURSES)
ARMS = {
    "native": "完整 Agent",
    "no_review": "关闭审阅",
    "no_chunk": "关闭分段",
    "no_vlm": "移除板书转写",
    "outline_native": "仅大纲 Agent",
}


def read(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(condition, label):
    if not condition:
        raise ValueError(f"Invalid benchmark data: {label}")


def paired(rows, lessons, baseline, other, field="text"):
    diff = [round(rows[k, baseline][field] - rows[k, other][field], 9) for k in lessons]
    return mean(diff), (sum(d > 0 for d in diff), diff.count(0), sum(d < 0 for d in diff))
