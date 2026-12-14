from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.context import user_context
from core.scheduler import (
    PhaseWorkspace,
    PreparationContext,
    SchedulerEngine,
    Scope,
    StepContext,
)
from core.scheduler.models import CancellationEvent
from plugins.input.plugin import InputPlugin, InputService
from plugins.prepare.plugin import _PREPARE_SETTINGS, PrepareService
from tests.support import FakeSettings


def make_plugin(tmp_path):
    settings = FakeSettings(
        {"prepare.download_chunk_seconds": 5}, specs=_PREPARE_SETTINGS
    )
    scheduler = SchedulerEngine(tmp_path)
    scheduler.register_pool("prepare", "download", "Download", default_limit=2)
    scheduler.register_pool("prepare", "ffmpeg", "Media", default_limit=2)
    ctx = SimpleNamespace(
        data_dir=tmp_path,
        scheduler=scheduler,
        service=lambda name: None,
        events=SimpleNamespace(emit=lambda *args, **kwargs: None),
    )
    source = InputPlugin()
    source._ctx = ctx
    ctx.require = {"settings": settings, "input": InputService(source)}.__getitem__
    return PrepareService(ctx)


def recording_meta():
    return {
        "class_id": "class",
        "sources": ["https://video.test/part.mp4"],
        "videos": ["v1"],
        "parts": [
            {
                "index": 0,
                "url": "https://video.test/part.mp4",
                "start": 0,
                "end": 10,
                "bit_rate": 8000,
            }
        ],
        "download_intervals": [(0, 5), (5, 10)],
        "services": [],
        "chunks_enabled": False,
    }


@pytest.mark.parametrize("failure", [None, "extract", "finalize"])
@user_context("u-alice")
def test_chunks_share_streaming_source_and_close_cache(tmp_path, monkeypatch, failure):
    plugin = make_plugin(tmp_path)
    starts, commands, handles = [], [], []
    finalized, complete = threading.Event(), threading.Event()

    class Handle:
        input_url = "http://127.0.0.1/cache"
        closed = False
        prefetch = False

        def set_prefetch(self, enabled):
            self.prefetch = enabled

        def wait(self):
            assert self.prefetch
            finalized.set()
            return SimpleNamespace(ok=failure != "finalize", error="cache failed")

        def close(self):
            self.closed = True

    def start(self, url, path, **kwargs):
        starts.append((url, path))
        handle = Handle()
        handles.append(handle)
        kwargs["on_progress"](7, 10)
        kwargs["on_progress"](10, 10)
        return handle

    def run(self, command):
        commands.append(command)
        if failure == "extract":
            raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr("plugins.input.download.MediaDownloader.start", start)
    monkeypatch.setattr(StepContext, "run_process", run)
    engine = plugin._ctx.scheduler
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    groups = plugin._recording_groups(recording_meta(), None, None)
    engine.create_phase("class", "prepare", groups)
    engine.start()
    try:
        assert complete.wait(2)
    finally:
        engine.stop()
    assert len(starts) == 1
    assert all(
        command[command.index("-i") + 1] == Handle.input_url for command in commands
    )
    assert handles[0].closed
    assert finalized.is_set() == (failure != "extract")
    phase = engine.snapshot().phases[0]
    assert bool(phase.meta.get("cancelled")) == (failure is not None)
    assert phase.meta["progress"]["download"] == {
        "completed": 10,
        "total": 10,
        "unit": "bytes",
    }
    if failure is None:
        for index in range(2):
            manifest = json.loads(
                PhaseWorkspace(tmp_path, "class", "prepare")
                .resolve(f"chunks/media_{index:04d}.json")
                .read_text()
            )
            assert manifest["parts"][0]["end"] - manifest["parts"][0]["start"] == 5
            assert manifest["parts"][0]["media_start"] == index * 5


@user_context("u-alice")
def test_recording_run_reuses_complete_cache(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    meta = recording_meta()
    cached = plugin._input.cache_path(meta, 0, meta["sources"][0])
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"complete recording")
    commands = []
    complete = threading.Event()

    def run(self, command):
        commands.append(command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(StepContext, "run_process", run)
    monkeypatch.setattr(
        "plugins.input.media_cache.MediaCache.start",
        lambda self: pytest.fail("Complete cache must not use the network"),
    )
    engine = plugin._ctx.scheduler
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    engine.create_phase("class", "prepare", plugin._recording_groups(meta, None, None))
    engine.start()
    try:
        assert complete.wait(2)
    finally:
        engine.stop()
    assert commands
    assert all(command[command.index("-i") + 1] == str(cached) for command in commands)
    assert cached.read_bytes() == b"complete recording"


@user_context("u-alice")
def test_recording_probe_reuses_cache_with_renewed_signed_url(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    meta = {
        "class_id": "class",
        "sources": ["https://video.test/part?token=new"],
        "videos": ["v1"],
    }
    path = plugin._input.cache_path(meta, 0, "https://video.test/part?token=old")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"original media")
    commands = []

    def probe(command):
        commands.append(command)
        return SimpleNamespace(stdout=b'{"format":{"duration":"10","bit_rate":"8000"}}')

    ctx = PreparationContext(
        "u-alice", Scope(id="class"), "prepare", CancellationEvent()
    )
    monkeypatch.setattr(ctx, "run_process", probe)
    plugin._recording_metadata(meta, ctx)
    assert commands[0][-1] == str(path)
    assert meta["duration"] == 10
    assert meta["download_intervals"] == [(0, 5), (5, 10)]


@pytest.mark.parametrize("lanes", [1, 2])
@user_context("u-alice")
def test_lossless_chunks_keep_audio_and_video_boundaries(tmp_path, lanes):
    import shutil

    from core.scheduler import GroupChannel, StepWorkspace
    from plugins.input.sources import read_audio, read_video

    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is required")
    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=sample_rate=16000",
            "-t",
            "3",
            "-c:v",
            "libx264",
            "-g",
            "20",
            "-threads",
            "1",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    plugin = make_plugin(tmp_path)
    plugin._download_lanes = lambda estimate: lanes
    meta = recording_meta()
    meta["parts"][0].update(url=str(source), end=3)
    meta["download_intervals"] = [(0, 1.3), (1.3, 2.7)]
    engine = plugin._ctx.scheduler
    complete = threading.Event()
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    engine.create_phase("class", "prepare", plugin._recording_groups(meta, None, None))
    engine.start()
    try:
        assert complete.wait(3)
    finally:
        engine.stop()
    phase = engine.snapshot().phases[0]
    assert not phase.meta.get("cancelled")
    assert all(not step.error for group in phase.groups for step in group.steps)
    with StepWorkspace(tmp_path, "class", "prepare", "verify") as workspace:
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "prepare",
            "verify",
            "verify",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        root = PhaseWorkspace(tmp_path, "class", "prepare")
        for index, (start, end) in enumerate(meta["download_intervals"]):
            manifest = json.loads(
                root.resolve(f"chunks/media_{index:04d}.json").read_text()
            )
            assert len(manifest["parts"]) == lanes
            for part in manifest["parts"]:
                path = str(root.resolve(part["path"]))
                duration = part["end"] - part["start"]
                expected_audio = b"".join(
                    read_audio(str(source), part["start"], duration, ctx=ctx)
                )
                audio = b"".join(
                    read_audio(path, part["media_start"], duration, ctx=ctx)
                )
                assert len(audio) == len(expected_audio)
                expected = list(
                    read_video(
                        str(source),
                        part["start"],
                        duration,
                        offset=part["start"],
                        fps=10,
                        ctx=ctx,
                    )
                )
                actual = list(
                    read_video(
                        path,
                        part["media_start"],
                        duration,
                        offset=part["start"],
                        fps=10,
                        ctx=ctx,
                    )
                )
                assert [frame.timestamp for frame in actual] == [
                    frame.timestamp for frame in expected
                ]
                for frame, reference in zip(actual, expected):
                    assert (frame.data == reference.data).all()


@user_context("u-alice")
def test_audio_decoding_continues_while_stt_is_busy(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    engine = plugin._ctx.scheduler
    engine.set_pool_limit("ffmpeg", 1)
    engine.register_pool("stt", "stt", "STT", default_limit=1)
    decoded, finished = threading.Event(), threading.Event()
    observed, requests = [], []
    engine._on_state_change = lambda state: (
        decoded.set()
        if state.phases
        and all(
            group.state == "completed"
            for group in state.phases[0].groups
            if group.id.startswith("audio_")
        )
        and all(pool["used"] == 0 for pool in state.pools if pool["id"] == "ffmpeg")
        else None,
        finished.set()
        if state.phases and state.phases[0].state == "completed"
        else None,
    )

    def run_process(ctx, command):
        Path(command[-1]).write_bytes(b"compressed")

    def read_audio(path, start, duration, *, ctx):
        requests.append((start, duration))
        yield b"\x01\x00" * round(duration * 16000)

    def transcribe(ctx, start, end):
        assert decoded.wait(2)
        pools = {pool["id"]: pool for pool in engine.snapshot().pools}
        assert pools["ffmpeg"]["used"] == 0
        assert pools["stt"]["used"] == 1
        observed.append(ctx.workspace.path(f"audio/{ctx.step_id}.pcm").read_bytes())

    monkeypatch.setattr(
        "core.scheduler.models.ProgressContext.run_process", run_process
    )
    monkeypatch.setattr("plugins.input.sources.read_audio", read_audio)
    meta = recording_meta()
    meta["parts"][0]["url"] = str(tmp_path / "source.mp4")
    meta.update(services=["stt"], stt_intervals=[(1, 6), (6, 9)])
    groups = plugin._recording_groups(
        meta, SimpleNamespace(run_stt_chunk=transcribe), None
    )
    engine.create_phase("class", "prepare", groups)
    engine.start()
    try:
        assert finished.wait(2)
        phase = engine.snapshot().phases[0]
        assert not phase.meta.get("cancelled"), [
            (step.id, step.error)
            for group in phase.groups
            for step in group.steps
            if step.error
        ]
        assert sorted(observed, key=len, reverse=True) == [
            b"\x01\x00" * 80000,
            b"\x01\x00" * 48000,
        ]
        assert sorted(requests) == [(1, 4), (5, 1), (6, 3)]
    finally:
        engine.stop()


@user_context("u-alice")
def test_video_preparation_continues_while_model_is_busy(tmp_path, monkeypatch):
    import numpy as np

    from plugins.vlm.plugin import VideoFrame, VLMPlugin
    from tests.support import FakeLLM, plugin_context

    plugin = make_plugin(tmp_path)
    engine = plugin._ctx.scheduler
    engine.set_pool_limit("ffmpeg", 1)
    engine.register_pool("llm", "llm", "LLM", default_limit=1)
    prepared, finished = threading.Event(), threading.Event()
    engine._on_state_change = lambda state: (
        prepared.set()
        if state.phases
        and all(
            group.state == "completed"
            for group in state.phases[0].groups
            if group.id.startswith("video_")
        )
        and all(pool["used"] == 0 for pool in state.pools if pool["id"] == "ffmpeg")
        else None,
        finished.set()
        if state.phases and state.phases[0].state == "completed"
        else None,
    )
    image = np.zeros((12, 16), dtype=np.uint8)
    decoded, calls = [], []

    def read_video(path, start, duration, *, offset, fps, ctx):
        decoded.append((start, duration, offset))
        for second in range(int(duration)):
            yield VideoFrame(image, offset + second)

    def recognize(params):
        assert prepared.wait(2)
        pools = {pool["id"]: pool for pool in engine.snapshot().pools}
        assert pools["ffmpeg"]["used"] == 0
        assert pools["llm"]["used"] == 1
        calls.append(params)
        return {"content": "", "finish_reason": "stop"}

    vlm = VLMPlugin()
    context = plugin_context(
        tmp_path,
        "vlm",
        services={
            "settings": FakeSettings({"vlm.fusion": False}),
            "llm": FakeLLM([recognize] * 5),
        },
    )
    context.scheduler = engine
    vlm.setup(context)

    def run_process(ctx, command):
        Path(command[-1]).write_bytes(b"compressed")

    monkeypatch.setattr(
        "core.scheduler.models.ProgressContext.run_process", run_process
    )
    monkeypatch.setattr("plugins.input.sources.read_video", read_video)
    meta = recording_meta()
    meta["parts"][0]["url"] = str(tmp_path / "source.mp4")
    meta.update(
        services=["vlm"],
        vlm_intervals=[(0, 6), (6, 9)],
        vlm_window_seconds=2,
    )
    meta["duration"] = 9
    service = SimpleNamespace(
        prepare_vlm_chunk=vlm.prepare_vlm_chunk,
        run_vlm_chunk=vlm.run_vlm_chunk,
        merge_records=vlm.merge_records,
    )
    engine.create_phase(
        "class", "prepare", plugin._recording_groups(meta, None, service)
    )
    engine.start()
    try:
        assert finished.wait(3)
        phase = engine.snapshot().phases[0]
        assert not phase.meta.get("cancelled"), [
            (step.id, step.error)
            for group in phase.groups
            for step in group.steps
            if step.error
        ]
        assert len(calls) == 2
        assert sorted(decoded) == [(0, 2, 0), (6, 2, 6)]
        root = PhaseWorkspace(tmp_path, "class", "prepare")
        assert np.load(
            root.resolve("vlm/vlm_0000/features.npy"), allow_pickle=False
        ).shape == (12, 9)
    finally:
        engine.stop()
        vlm.teardown()
