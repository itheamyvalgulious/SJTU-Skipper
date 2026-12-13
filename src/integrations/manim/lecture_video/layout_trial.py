"""Prepare an isolated single-scene experiment without changing its source run."""

import json
from dataclasses import asdict
from pathlib import Path

from . import contracts
from .quality import verdict
from .storage import digest, read, write


def prepare_trial(parent, out, variant, scene_id, settings, *, reaudit=False):
    parent, out = Path(parent).resolve(), Path(out).resolve()
    if out == parent or parent in out.parents or out in parent.parents:
        raise ValueError("Layout trial must use a separate output directory")
    identity = {"parent": str(parent), "variant": variant, "scene": scene_id}
    if reaudit:
        identity["reaudit"] = True
    if (out / "manifest.json").exists():
        existing = json.loads(read(out / "manifest.json"))
        if any(
            existing.get("layout_trial", {}).get(k) != v for k, v in identity.items()
        ):
            raise ValueError(
                "Output belongs to a different trial; choose another --out"
            )
        return out
    if out.exists() and any(out.iterdir()):
        raise ValueError(
            "Trial output must be empty; no existing files will be replaced"
        )
    original = json.loads(read(parent / "manifest.json"))
    if original.get("status") not in ("planned", "planned_with_warnings"):
        raise ValueError("Layout trial requires reviewed planning artifacts")
    source = (parent / "source.md").read_bytes()
    if digest(source) != original["source"]["source_id"]:
        raise ValueError("Source hash changed")
    outline = read(parent / "outline.md")
    board = read(parent / variant / "storyboard.md")
    if (
        digest(outline.encode()) != original["approved_outline"]
        or digest(board.encode()) != original["approved_hashes"][variant]
    ):
        raise ValueError("Approved planning changed; review it before a layout trial")
    lines = len(source.decode("utf-8-sig").splitlines())
    parsed = contracts.storyboard(
        board, lines, contracts.outline(outline, lines), variant
    )
    if scene_id not in {s["id"] for s in parsed["scenes"]}:
        raise ValueError("Unknown scene ID")
    state = original.get("scenes", {}).get(variant + "/" + scene_id, {})
    code = read(parent / variant / "scenes" / f"{scene_id}.py")
    if digest(code.encode()) != state.get("successful_code", {}).get("hash"):
        raise ValueError(
            "Trial requires the unchanged successfully rendered scene code"
        )
    audit = state.get("quality", {}).get("final") or state.get("quality", {}).get(
        "preview", {}
    )
    if not audit.get("review") or audit.get("verdict") != "REVISE":
        raise ValueError(
            "Trial requires an existing REVISE report; no new review is requested automatically"
        )
    review = read(Path(audit["review"]))
    if verdict(review) != ("REVISE", "VISUAL") and not reaudit:
        raise ValueError("Layout repair requires a visual repair request")
    manifest = {
        k: original[k]
        for k in (
            "version",
            "source",
            "explicit_input",
            "status",
            "approved_outline",
            "approved_hashes",
            "approval_context",
            "coverage",
            "content_verdict",
            "content_warning",
            "content_revisions_used",
        )
        if k in original
    }
    manifest.update(
        settings=asdict(settings),
        mode="live",
        calls=[],
        stages={},
        human_review="not_run",
        visual_review="not_run",
        videos="not_generated",
        layout_trial=dict(
            identity,
            parent_calls=len(original["calls"]),
            baseline_video=state.get("video"),
        ),
    )
    manifest["scenes"] = {
        variant + "/" + scene_id: {
            "repair_budget": 1,
            "layout_seed": {
                "code": str(out / "baseline/scene.py"),
                "hash": digest(code.encode()),
                "review": str(out / "baseline/review.md"),
                "reaudit": reaudit,
            },
        }
    }
    write(out / "source.md", source)
    write(out / "outline.md", outline)
    for name, expected in original["approved_hashes"].items():
        data = (parent / name / "storyboard.md").read_bytes()
        if digest(data) != expected:
            raise ValueError("Approved storyboard changed: " + name)
        write(out / name / "storyboard.md", data)
    write(out / "baseline/scene.py", code)
    write(out / "baseline/review.md", review)
    write(out / "manifest.json", manifest)
    return out
