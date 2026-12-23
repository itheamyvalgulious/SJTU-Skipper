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
