"""Select declared Markdown dependencies, without interpreting mathematical meaning."""

import re

from . import contracts


def scene_context(outline, scene_md):
    contracts.header(outline, "Course Outline")
    parts = contracts.blocks(outline, 2)
    nodes = {k: v for k, v in parts if re.fullmatch(r"K\d+", k)}
    front = scene_md.split("\n### ", 1)[0]
    needed = {k.strip() for k in contracts.field(front, "Knowledge").split(",")}
    pending = list(needed)
    while pending:
        key = pending.pop()
        contracts.require(key in nodes, f"Unknown knowledge node {key}")
        dependencies = contracts.field(nodes[key], "Dependencies")
        for dependency in contracts.dependency_items(dependencies):
            if dependency.startswith("K") and dependency not in needed:
                needed.add(dependency)
                pending.append(dependency)

    # Keep shared notation and narrative, but not the course-wide coverage index.
    return "# Course Outline\n\n" + "".join(
        f"## {key}\n{body}"
        for key, body in parts
        if key in needed or (key not in nodes and key != "Coverage and uncertainty")
    )
