"""Validate the census of illustrations cited by the archived notes."""

import hashlib
from collections import Counter

from ..common import COURSES, LESSONS, check, read


def tables(export=None):
    rows = read("imagebench/scores.csv")
    pool = [(r["lesson"], r["sha256"]) for r in rows]
    check(len(pool) == len(set(pool)) == 54 and all(k in LESSONS for k, _ in pool), "SVG pool")
    if export:
        available = Counter()
        for k in LESSONS:
            folder = export / "notes/archive" / k
            text = (folder / "note_knowledge.md").read_text(encoding="utf-8")
            for f in (folder / "tikz-graphs").glob("*.svg"):
                if f.relative_to(folder).as_posix() in text:
                    available[k, hashlib.sha256(f.read_bytes()).hexdigest()] += 1
        check(available == Counter(pool), "referenced SVG files")
    for r in rows:
        check(r["description"] and r["observation"] and r["detail"] in {"0", "1", "2"}, r["sha256"])
        check({r["recognizable"], r["aligned"]} <= {"0", "1"}, r["lesson"])
    groups = []
    for course, label in COURSES.items():
        part = [r for r in rows if r["lesson"].startswith(course + "_")]
        details = Counter(r["detail"] for r in part)
        groups.append((label, len(part), sum(int(r["recognizable"]) for r in part),
                       sum(int(r["aligned"]) for r in part), details["2"], details["1"], details["0"]))
    groups.append(("合计", *map(sum, zip(*(r[1:] for r in groups)))))
    yield "ImageRows", groups


def evidence(notes):
    tasks = read("imagebench/tasks.csv")
    check(len({(r["lesson"], r["item"]) for r in tasks}) == len(tasks) == 36, "visual tasks")
    check(Counter(r["lesson"] for r in tasks) == {k: 3 for k in LESSONS}, "task coverage")
    anchors = {(r["lesson"], r["item"]) for r in read("notebench/anchors.csv")}
    check(all((r["lesson"], r["item"]) in anchors and r["task"] for r in tasks), "anchors")
    result = {}
    for r in read("imagebench/evidence.csv"):
        key = r["lesson"], r["method"]
        lines = list(map(int, r["lines"].split()))
        check(key in notes and key not in result and len(lines) == 3, key)
        code = r["scores"]
        check(len(code) == 12 and set(code) <= set("012"), key)
        total = 0
        for j, n in enumerate(lines):
            v = list(map(int, code[4*j:4*j+4]))
            check(n >= 0 and bool(n) == bool(v[0]) == any(v), key)
            if n and "source" in notes[key]:
                check(notes[key]["source"].splitlines()[n-1].strip(), key)
            total += sum(x*w for x, w in zip(v, (5, 4, 3, 3)))
        result[key] = total/6
    check(result.keys() == notes.keys(), "visual evidence")
    return result
