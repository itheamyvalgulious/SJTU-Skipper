import json
from types import SimpleNamespace as NS

import pytest

from core.class_material import recognition_feed
from core.context import user_context
from core.scheduler import PhaseWorkspace


@pytest.mark.parametrize("stream,summary", [("stt", "transcript"), ("vlm", "visual")])
@pytest.mark.parametrize("old", ["", '{"start":0,"text":"stale"}\n'])
def test_feed_excludes_previous_run(tmp_path, stream, summary, old):
    with user_context("1"):
        workspace = PhaseWorkspace(tmp_path, "lecture", "prepare")
        final = workspace.resolve(f"{summary}.jsonl")
        final.parent.mkdir(parents=True, exist_ok=True)
        final.write_text(old)
        steps = []
        for i, state in enumerate(("completed", "pending", "running", "completed")):
            step = NS(id=f"{stream}_{i:04}", state=state, error=None)
            steps.append(step)
            path = workspace.resolve(f"{stream}/{step.id}.jsonl")
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"start": 4 - i, "text": str(i)}) + "\n")
        group = NS(id="merge", state="pending", steps=steps)
        phase = NS(
            class_id="lecture",
            phase="prepare",
            state="running",
            meta={"mode": "recording"},
            groups=[group],
        )
        ctx = NS(data_dir=tmp_path, scheduler=NS(snapshot=lambda: NS(phases=[phase])))

        def texts():
            return [r["text"] for r in recognition_feed(ctx, "lecture", stream)["entries"]]

        assert texts() == ["3", "0"]
        final.write_text('{"start":0,"text":"merged"}\n')
        group.state = "completed"
        assert texts() == ["merged"]
        group.state = "pending"
        phase.meta["mode"] = "live"
        assert texts() == ["merged"]
