import io
import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from test_stt_streaming import StreamingProvider, context

from core.context import user_context
from core.scheduler import (
    GroupChannel,
    PhaseWorkspace,
    SchedulerEngine,
    StepGroupSpec,
    StepSpec,
    StepWorkspace,
)
from plugins.input.sources import FFmpegSource, SourceSpec
from plugins.stt.errors import STTError
from plugins.stt.plugin import STTPlugin
from plugins.vlm.plugin import _VLM_SETTINGS, VideoFrame, VLMPlugin
from tests.support import FakeSettings, plugin_context


@pytest.mark.parametrize("interval,window", [(20, 20), (200, 20), (300, 20), (10, 20)])
def test_recording_global_cadence(tmp_path, monkeypatch, interval, window):
    plugin = VLMPlugin()
    plugin._setting = FakeSettings({"vlm.max_frames": 0}, specs=_VLM_SETTINGS).get
    decoded = []

    def read_video(path, start, duration, *, offset, **kwargs):
        decoded.append((offset, offset + duration))
        for stamp in range(int(offset), int(offset + duration)):
            yield VideoFrame(np.zeros((2, 2), dtype=np.uint8), stamp)

    monkeypatch.setattr("plugins.input.sources.read_video", read_video)
    duration = 625
    manifest = {
        "parts": [
            {"path": "a", "start": 0, "end": 307, "media_start": 0},
            {"path": "b", "start": 307, "end": duration, "media_start": 0},
        ],
    }
    ctx = SimpleNamespace(is_cancelled=lambda: False)
    expected = [
        (start, min(duration, start + min(interval, window)))
        for start in range(0, duration, interval)
    ]
    frames = [plugin._frames(ctx, manifest, start, end) for start, end in expected]
    assert [[f.timestamp for f in batch] for batch in frames] == [
        list(range(a, b)) for a, b in expected
    ]
    assert sum(b - a for a, b in decoded) == sum(b - a for a, b in expected)


@pytest.mark.parametrize("interval,window", [(20, 20), (200, 20), (300, 20), (10, 20)])
def test_live_cadence(monkeypatch, interval, window):
    cancel = threading.Event()
    ctx = SimpleNamespace(
        channel=GroupChannel(),
        cancel_event=cancel,
        is_cancelled=cancel.is_set,
        report_progress=lambda *args, **kwargs: None,
    )
    channel = ctx.channel.channel("video", maxsize=100)
    pixels = b"P5\n1 1\n255\n\x01"
    process = SimpleNamespace(stdout=io.BytesIO(pixels * 325), wait=lambda: 0)
    source = FFmpegSource(
        SourceSpec("live"),
        ctx,
        audio=False,
        video=True,
        fps=1,
        video_seconds=window,
        video_interval=interval,
        max_frames=0,
    )
    monkeypatch.setattr(source, "_process", lambda command: process)
    source._video()
    items = []
    from core.scheduler import EOF

    while (item := channel.get(cancel)) is not EOF:
        items.append(item)
    expected = [
        (start, min(325, start + min(window, interval)))
        for start in range(0, 325, interval)
    ]
    assert [(item["start"], item["end"]) for item in items] == expected
    assert [[stamp for stamp, _ in item["frames"]] for item in items] == [
        list(range(a, b)) for a, b in expected
    ]


@pytest.mark.parametrize(
    "failure", [STTError("rate limit", status_code=429), ConnectionError("offline")]
)
@user_context("student")
def test_failed_stt_step_allows_downstream(tmp_path, monkeypatch, failure):
    providers = []

    def create(*args, **kwargs):
        provider = StreamingProvider()
        if not providers:

            def reject(**kwargs):
                raise failure

            provider.stream = reject
        providers.append(provider)
        return provider

    monkeypatch.setattr("plugins.stt.plugin.providers.create_provider", create)
    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    root = PhaseWorkspace(tmp_path, "lecture", "prepare")
    root.resolve("audio").mkdir(parents=True)
    root.resolve("audio/stt_0000.pcm").write_bytes(b"\x01\x00" * 1600)
    root.resolve("audio/stt_0001.pcm").write_bytes(b"\x01\x00" * 1600)
    from core.scheduler import FileSpec

    engine = SchedulerEngine(tmp_path)
    done = threading.Event()
    groups = []
    for index in range(2):
        name = f"stt_{index:04d}"
        groups.append(
            StepGroupSpec(
                name,
                (
                    StepSpec(
                        name,
                        lambda ctx, index=index: plugin.run_stt_chunk(
                            ctx, index, index + 0.1
                        ),
                        reads=(FileSpec(phase="prepare", path=f"audio/{name}.pcm"),),
                        writes=(f"stt/{name}.jsonl",),
                    ),
                ),
                depends_on=("stt_0000",) if index else (),
            )
        )
    groups.append(
        StepGroupSpec(
            "after",
            (StepSpec("after", lambda ctx: done.set()),),
            depends_on=("stt_0001",),
        )
    )
    engine.create_phase("lecture", "prepare", groups)
    engine.start()
    try:
        assert done.wait(2)
    finally:
        engine.stop()
        plugin.teardown()
    phase = engine.snapshot().phases[0]
    assert not phase.meta.get("cancelled")
    assert root.resolve("stt/stt_0000.jsonl").read_bytes() == b""
    assert json.loads(root.resolve("stt/stt_0001.jsonl").read_text())["start"] == 1


@pytest.mark.parametrize(
    "failure", [STTError("rate limit", status_code=429), ConnectionError("offline")]
)
@user_context("student")
def test_live_stt_recovers_after_request_failure(tmp_path, monkeypatch, failure):
    providers = []

    def create(*args, **kwargs):
        provider = StreamingProvider()
        if not providers:

            def reject(**kwargs):
                raise failure

            provider.stream = reject
        providers.append(provider)
        return provider

    monkeypatch.setattr("plugins.stt.plugin.providers.create_provider", create)
    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            ctx = context(workspace)
            channel = ctx.channel.channel("audio", maxsize=4)
            for index in range(3):
                channel.put(
                    {
                        "pcm": b"\x01\x00" * 1600,
                        "start": index / 10,
                        "end": (index + 1) / 10,
                    }
                )
            channel.close()
            plugin.run_stt_live(ctx)
            records = [
                json.loads(line)
                for line in workspace.path("transcript.jsonl").read_text().splitlines()
            ]
            assert [(round(r["start"], 3), round(r["end"], 3)) for r in records] == [
                (0.1, 0.3)
            ]
            assert not ctx.is_cancelled()
            assert len(providers) == 2
    finally:
        plugin.teardown()
