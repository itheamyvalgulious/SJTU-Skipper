from pathlib import Path

from .storage import digest


def inspect(path):
    path = Path(path).resolve()
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    flags = []
    if len(text.splitlines()) < 20:
        flags.append("short_requires_review")
    if "未审阅" in text:
        flags.append("unreviewed_marker")
    return {
        "path": str(path),
        "source_id": digest(raw),
        "bytes": len(raw),
        "title": next(
            (s.lstrip("# ") for s in text.splitlines() if s.startswith("# ")),
            path.parent.name,
        ),
        "lines": len(text.splitlines()),
        "status": flags or ["unverified"],
    }


def numbered(text):
    return "\n".join(f"L{i}: {line}" for i, line in enumerate(text.splitlines(), 1))


def discover(root):
    groups = {}
    for path in sorted(Path(root).glob("*/knowledge.md")):
        item = inspect(path)
        if item["source_id"] in groups:
            groups[item["source_id"]]["aliases"].append(str(path.resolve()))
        else:
            item["aliases"] = []
            groups[item["source_id"]] = item
    return list(groups.values())
