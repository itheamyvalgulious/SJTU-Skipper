"""Number the published lecture without changing the source text."""


def numbered(lines: list[str], selected: set[int] | None = None) -> str:
    return "\n".join(
        f"L{i}: {line}"
        for i, line in enumerate(lines, 1)
        if selected is None or i in selected
    )
