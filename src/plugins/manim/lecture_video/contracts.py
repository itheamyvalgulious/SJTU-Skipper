"""Only structural validation. Evidence bounds are NOT mathematical verification."""

import re


class ContractError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ContractError(message)


def field(text, key):
    values = re.findall(r"^" + re.escape(key) + r":[ \t]*(.*)$", text, re.MULTILINE)
    require(len(values) == 1 and values[0].strip(), f"Expected unique nonempty {key}")
    if key in ("Screen", "Narration", "Action"):
        match = re.search(
            r"^"
            + key
            + r":[ \t]*(.*?)(?=^(?:Seconds|Screen|Narration|Action):|^#{1,6} |\Z)",
            text,
            re.MULTILINE | re.DOTALL,
        )
        return match[1].strip()
    return values[0].strip()


def section(text, title, level=3):
    pattern = r"^" + "#" * level + " " + re.escape(title) + r"\s*$"
    require(
        len(re.findall(pattern, text, re.MULTILINE)) == 1, f"Expected section {title}"
    )
    require(bool(dict(blocks(text, level))[title].strip()), f"Empty section {title}")


def blocks(text, level):
    pattern = r"^" + "#" * level + r" ([^\n]+)(?:\n|\Z)"
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    return [
        (
            m[1].strip(),
            text[
                m.end() : matches[i + 1].start() if i + 1 < len(matches) else len(text)
            ],
        )
        for i, m in enumerate(matches)
    ]


def evidence(value, lines):
    """Parse explicit line IDs/ranges; a singleton is the same closed interval."""
    ranges = []
    for part in value.split(","):
        m = re.fullmatch(r"L(\d+)(?:-L(\d+))?", part.strip())
        require(m is not None, f"Invalid evidence {part!r}; expected L12 or L12-L34")
        start, end = int(m[1]), int(m[2] or m[1])
        require(
            1 <= start <= end <= lines,
            f"Evidence out of bounds {part}; source has {lines} lines",
        )
        ranges.append((start, end))
    return ranges


def sequential(ids, prefix):
    require(bool(ids), f"Missing {prefix} nodes")
    require(
        ids == [f"{prefix}{i:02d}" for i in range(1, len(ids) + 1)],
        f"Invalid {prefix} sequence",
    )


def header(text, title):
    require(text.startswith(f"# {title}\n"), f"Expected # {title}; no outer fences")
    headings = [k for k, _ in blocks(text, 2)]
    require(len(headings) == len(set(headings)), "Duplicate section heading")


def dependency_items(value):
    """Split declared references, preserving punctuation in external premise prose."""
    # A delimiter is structural only before another explicit dependency token.
    # In particular, commas in external mathematical expressions are not fields.
    parts = re.split(
        r"[,;，；]\s*(?=(?:K\d+|none)(?:\s*[,;，；]|\s*$)|external:\s*)", value
    )
    result = [part.strip() for part in parts]
    for item in result:
        require(
            bool(re.fullmatch(r"K\d+|none", item))
            or (
                item.startswith("external: ") and bool(item[len("external:") :].strip())
            ),
            f"Invalid dependency {item!r}; expected Kxx, none or external: premise",
        )
    return result


def outline(text, lines):
    header(text, "Course Outline")
    for name in ("Lecture", "Narrative", "Coverage and uncertainty"):
        section(text, name, 2)
    nodes = {k: v for k, v in blocks(text, 2) if re.fullmatch(r"K\d+", k)}
    sequential(list(nodes), "K")
    core = []
    dependencies = {}
    for key, body in nodes.items():
        priority = field(body, "Priority")
        require(priority in ("core", "support", "optional"), "Invalid priority")
        if priority == "core":
            core.append(key)
        field(body, "Role")
        evidence(field(body, "Evidence"), lines)
        dependencies[key] = []
        for dep in dependency_items(field(body, "Dependencies")):
            require(
                dep == "none" or dep.startswith("external: ") or dep in nodes,
                f"Unknown dependency {dep}",
            )
            if dep in nodes:
                dependencies[key].append(dep)
        for name in ("Statement", "Visual opportunity", "Caveats"):
            section(body, name)

    checked = set()

    def visit(key, stack):
        if key in checked:
            return
        require(key not in stack, "Cyclic dependencies")
        for dep in dependencies[key]:
            visit(dep, stack | {key})
        checked.add(key)

    for key in nodes:
        visit(key, set())
    require(bool(core), "Missing core nodes")
    return {"markdown": text, "nodes": list(nodes), "core": core}


def positive(value):
    require(bool(re.fullmatch(r"[1-9]\d*", value)), "Duration must be positive integer")
    return int(value)


def parse_sections(text: str, duration: int) -> list[dict]:
    sections = blocks(text, 4)
    sequential([key for key, _ in sections], "S")
    require(text.lstrip().startswith("#### S01\n"), "Expected S01 first")
    result = []
    for key, body in sections:
        result.append(
            {
                "id": key,
                "seconds": positive(field(body, "Seconds")),
                "screen": field(body, "Screen"),
                "narration": field(body, "Narration"),
                "action": field(body, "Action"),
            }
        )
    require(sum(item["seconds"] for item in result) == duration, "Section sum mismatch")
    return result


def parse_timing(text: str) -> dict:
    header, sep, body = text.partition("\n")
    require(sep and header.startswith("Duration:"), "Expected Duration first")
    duration = positive(field(text, "Duration"))
    require(body.lstrip().startswith("### Sections\n"), "Expected Sections")
    content = body.lstrip().split("\n", 1)[1]
    require(
        not re.search(r"^#{1,3} |^#{5,} ", content, re.MULTILINE),
        "Unexpected timing heading",
    )
    require(
        not re.search(r"^\s*(?:~{3,}|\x60{3,})", text, re.MULTILINE), "Unexpected fence"
    )
    sections = parse_sections(content, duration)
    return {"duration": duration, "sections": sections}


def merge_timings(board: dict, timings: list[str]) -> str:
    replacements = {}
    for scene, timing in zip(board["scenes"], timings, strict=True):
        duration, sections = timing.split("\n", 1)
        markdown = re.sub(
            r"^Duration:.*$", duration, scene["markdown"], count=1, flags=re.MULTILINE
        )
        replacements[scene["id"]] = re.sub(
            r"^### Sections[ \t]*\n.*?(?=^### |\Z)",
            lambda _, sections=sections: sections.strip() + "\n",
            markdown,
            count=1,
            flags=re.MULTILINE | re.DOTALL,
        )
    return re.sub(
        r"^## (C\d+)[ \t]*\n.*?(?=^## |\Z)",
        lambda m: replacements[m[1]],
        board["markdown"],
        flags=re.MULTILINE | re.DOTALL,
    )


def storyboard(text, lines, course):
    header(text, "Storyboard")
    intro = text.split("\n## ", 1)[0]
    require(field(intro, "Variant") == "concise", "Expected Variant: concise")
    field(intro, "Title")
    target = positive(field(intro, "TargetSeconds"))
    require(180 <= target <= 300, "Target outside 180–300 seconds")
    scenes = []
    for key, body in blocks(text, 2):
        if key in ("Coverage exceptions", "Timing rationale"):
            require(body.strip(), f"Empty section {key}")
        else:
            scenes.append((key, body))
    sequential([k for k, _ in scenes], "C")
    covered, result = set(), []
    for key, body in scenes:
        front = body.split("\n### ", 1)[0]
        field(front, "Title")
        refs = {v.strip() for v in field(front, "Knowledge").split(",")}
        require(refs <= set(course["nodes"]), "Unknown Knowledge reference")
        covered |= refs
        evidence(field(front, "Evidence"), lines)
        duration = positive(field(front, "Duration"))
        for name in (
            "Objective",
            "Math",
            "Visual",
            "Sections",
            "Preconditions and caveats",
        ):
            section(body, name)
        section_body = dict(blocks(body, 3))["Sections"]
        cues = parse_sections(section_body, duration)
        result.append(
            {
                "id": key,
                "duration": duration,
                "sections": cues,
                "markdown": f"## {key}\n{body}",
            }
        )
    missing = sorted(set(course["core"]) - covered)
    require(
        not missing or "\n## Coverage exceptions\n" in text,
        "Core coverage missing: " + str(missing),
    )
    total = sum(s["duration"] for s in result)
    require(
        0.8 * target <= total <= 1.2 * target or "\n## Timing rationale\n" in text,
        "Timing outside tolerance; add Timing rationale",
    )
    return {
        "markdown": text,
        "scenes": result,
        "estimated_seconds": total,
        "missing_core": missing,
        "core_coverage": (len(course["core"]) - len(missing)) / len(course["core"]),
    }


def review(text):
    header(text, "Review")
    verdict = field(text, "Verdict")
    require(verdict in ("PASS", "REVISE", "BLOCKED"), "Invalid verdict")
    for name in ("Findings", "Coverage", "Notes"):
        section(text, name, 2)
    require(
        verdict != "PASS" or not re.search(r"\[P[01]\]", text),
        "PASS contradicts P0/P1 findings",
    )
    return verdict
