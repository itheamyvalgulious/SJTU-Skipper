"""Operational delivery policy; review verdicts are never rewritten."""

QUALITY_REVISIONS = 3
VISUAL_REVISIONS = 1


def delivery_status(auto_recover, warnings):
    if warnings:
        return "assembled_with_warnings"
    return "assembled_model_reviewed" if auto_recover else "assembled_unreviewed"


def write_quality_report(directory, status, warnings):
    from .storage import write

    write(
        directory / "quality-report.json",
        {
            "status": status,
            "warnings": warnings,
            "human_review": "not_run",
            "scope": "Sampled model review; not a mathematical guarantee",
        },
    )
    text = (
        "# Quality Report\n\nStatus: "
        + status
        + "\n\n模型审核基于抽帧；未做人工全片审核，不构成数学正确性保证。\n"
    )
    if not warnings:
        text += "\n本次交付未记录未解决项；若未启用自动审核，不代表质量通过。\n"
    for item in warnings:
        text += "\n## " + item["scope"] + "\n\nVerdict: " + item["verdict"] + "\n\n"
        if "scene_start_seconds" in item:
            text += f"本分镜在整片中起于 {item['scene_start_seconds']:.3f}s；下方审核时间戳为分镜内时间。\n\n"
        text += item.get("details", item.get("reason", "")) + "\n"
        if item.get("review"):
            text += "\n原始审核：" + item["review"] + "\n"
    write(directory / "quality-report.md", text)
