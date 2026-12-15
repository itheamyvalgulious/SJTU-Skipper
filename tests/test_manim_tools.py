from concurrent.futures import CancelledError
from unittest.mock import Mock

import pytest

from plugins.manim.lecture_video.tools import (
    SceneTools,
    finish_extension,
    scene_extension,
)
from plugins.manim.model import EDITOR_ROLE, REVIEW_ROLE
from tests.test_manim_render import _SCENE

TIMING = """Duration: 2
### Sections
#### S01
Seconds: 1
Screen: A
Narration: A
Action: A
#### S02
Seconds: 1
Screen: B
Narration: B
Action: B
"""


def test_preview(tmp_path):
    ctx = Mock(is_cancelled=lambda: False)
    import subprocess

    ctx.run_process = lambda cmd: subprocess.run(cmd, capture_output=True, check=True)
    roles = {
        EDITOR_ROLE: {"supports_images": False},
        REVIEW_ROLE: {"supports_images": True},
    }
    state = SceneTools(ctx, tmp_path, [], roles)
    lookup = {"id": state}.get
    render, frame = scene_extension(lookup).tools
    finish = finish_extension(lookup).completion_hooks[0]
    workspace = {name: tmp_path / name for name in ("scene.py", "timing.md")}
    call = {
        "owner_session_id": "id",
        "role": EDITOR_ROLE,
        "workspace": workspace,
        "parameters": {},
    }
    assert (
        render.handler(dict(call, parameters={"x": 0}))["details"]["code"]
        == "invalid_arguments"
    )
    assert render.handler(call)["isError"]
    workspace["scene.py"].write_text("(")
    workspace["timing.md"].write_text(TIMING)
    assert render.handler(call)["details"]["code"] == "invalid_code"
    workspace["scene.py"].write_text(_SCENE)
    assert finish.handler(call)["continue"]
    preview = render.handler(call)["details"]
    assert preview["ok"], preview
    assert preview["duration_ms"] == pytest.approx(600, abs=40)
    assert [s["section_id"] for s in preview["sections"]] == ["S01", "S02"]
    cues = state.previews[preview["revision"]]
    first = cues[0]["path"]
    before = first.stat().st_mtime_ns
    assert render.handler(call)["details"] == preview
    assert first.stat().st_mtime_ns == before
    params = {"video_number": 1, "timestamp_ms": 0}
    assert frame.handler(dict(call, parameters=params))["isError"]
    frozen = tmp_path / "snapshot"
    frozen.write_text(TIMING)
    review = dict(
        call,
        role=REVIEW_ROLE,
        parameters=params,
        workspace={**workspace, "timing.md": frozen},
    )
    workspace["timing.md"].write_text(TIMING.replace("Screen: B", "Screen: C"))
    assert frame.handler(dict(review, workspace=workspace))["isError"]
    assert frame.handler(review)["content"][1]["mimeType"] == "image/png"
    assert finish.handler(call)["continue"]
    workspace["timing.md"].write_text(TIMING)
    first.write_bytes(b"broken")
    assert render.handler(call)["details"] == preview
    assert finish.handler(call) is None
    assert state.final[0] == preview["revision"]
    ctx.is_cancelled = lambda: True
    with pytest.raises(CancelledError):
        render.handler(call)
    state.close()
    assert render.handler(call)["isError"]
