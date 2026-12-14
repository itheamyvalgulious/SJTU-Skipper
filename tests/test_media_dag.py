from __future__ import annotations

import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from core.context import user_context
from core.scheduler import (
    FileSpec,
    GroupChannel,
    PhaseWorkspace,
    PreparationContext,
    Scope,
    StepContext,
    StepWorkspace,
)
from core.scheduler.models import CancellationEvent
from plugins.input.plugin import InputPlugin, InputService
from plugins.input.sources import FFmpegSource, SourceSpec
from plugins.notes.pipeline import NotesPipeline
from plugins.notes.plugin import NotesService
from plugins.prepare.plugin import _PREPARE_SETTINGS, PrepareService, intervals
from plugins.prepare.recording import overlaps
from plugins.vlm.plugin import _VLM_SETTINGS, VideoFrame, VLMPlugin
from tests.support import FakeSettings


def test_half_open_intervals_keep_partial_tail():
    assert intervals(25, 10) == [(0, 10), (10, 20), (20, 25)]
    assert intervals(20, 10) == [(0, 10), (10, 20)]
    assert not overlaps((0, 10), (10, 20))
    assert overlaps((0, 10), (9, 20))


def media_plugin(tmp_path, settings):
    notes = NotesService(NotesPipeline())
    scheduler = SimpleNamespace(
        list_pools=lambda: [
            {"id": "download", "limit": 8},
            {"id": "ffmpeg", "limit": 4},
            {"id": "llm", "limit": 8},
        ]
    )
    settings = FakeSettings(settings, specs=_PREPARE_SETTINGS)
    ctx = SimpleNamespace(
        service=lambda name: notes if name == "notes" else None,
        scheduler=scheduler,
        data_dir=tmp_path,
    )
    source = InputPlugin()
    source._ctx = ctx
    ctx.require = {"settings": settings, "input": InputService(source)}.__getitem__
    return PrepareService(ctx)


@user_context("u-alice")
def test_independent_chunk_lengths_build_exact_overlap_dag(tmp_path, monkeypatch):
    plugin = media_plugin(
        tmp_path,
        {
            "prepare.download_chunk_seconds": 10,
            "stt.chunk_seconds": 6,
            "vlm.chunk_seconds": 8,
            "notes.chunk_seconds": 9,
            "notes.overlap_seconds": 2,
        },
    )
    probe = PreparationContext(
        "u-alice", Scope(id="class"), "prepare", CancellationEvent()
    )
    monkeypatch.setattr(
        probe,
        "run_process",
        lambda command: SimpleNamespace(
            stdout=b'{"format":{"duration":"25","bit_rate":"8000000"}}'
        ),
    )
    meta = {
        "sources": ["source.mp4"],
        "services": ["stt", "vlm"],
        "chunks_enabled": True,
        "vlm_window_seconds": 3,
        "class_id": "class",
    }
    plugin._recording_metadata(meta, probe)
    service = SimpleNamespace(
        run_stt_chunk=lambda *args: None,
        prepare_vlm_chunk=lambda *args: None,
        run_vlm_chunk=lambda *args: None,
    )
    groups = {
        group.id: group for group in plugin._recording_groups(meta, service, service)
    }
    assert groups["audio_0001"].depends_on == ("download_0000", "download_0001")
    assert groups["stt_0001"].depends_on == ("audio_0001",)
    assert groups["stt_0004"].steps[0].meta == {"start": 24.0, "end": 25.0}
    assert groups["video_0001"].depends_on == ("download_0000", "download_0001")
    assert groups["vlm_0001"].depends_on == ("video_0001",)
    assert groups["chunk_note_0001"].depends_on == (
        "stt_0001",
        "stt_0002",
        "vlm_0000",
        "vlm_0001",
        "vlm_0002",
    )
    assert groups["chunk_note_0002"].steps[0].meta == {
        "start": 18.0,
        "end": 25.0,
        "context_start": 16.0,
    }
    reads = groups["chunk_note_0002"].steps[0].reads
    assert FileSpec(phase="prepare", path="stt/stt_0002.jsonl") in reads
    assert FileSpec(phase="prepare", path="stt/stt_0001.jsonl") not in reads
    assert groups["chunk_note_0002"].steps[0].quota_fn(None) == {"llm": 1}
    assert groups["download_0000"].steps[0].quota_fn(None) == {
        "download": 1,
    }
    assert groups["video_0000"].steps[0].quota_fn(None) == {"ffmpeg": 1}
    assert groups["video_0003"].steps[0].quota_fn(None) == {"ffmpeg": 1}
    assert groups["vlm_0000"].steps[0].quota_fn(None) == {"llm": 1}
    assert groups["vlm_0003"].steps[0].quota_fn(None) == {"llm": 1}
    assert plugin._download_lanes(100_000_000) == 4
    assert plugin._download_lanes(2_048_000_000) == 8
    plugin._ctx.scheduler.list_pools = lambda: [
        {"id": "download", "limit": 2},
        {"id": "ffmpeg", "limit": 4},
    ]
    assert plugin._download_lanes(100_000_000) == 2
    plugin._ctx.scheduler.list_pools = lambda: [
        {"id": "download", "limit": 64},
        {"id": "ffmpeg", "limit": 2},
    ]
    assert plugin._download_lanes(2_048_000_000) == 64
    order = [group.id for group in plugin._recording_groups(meta, service, service)]
    assert order.index("stt_0000") < order.index("download_0001")
    assert order.index("vlm_0000") < order.index("download_0001")


@user_context("u-alice")
def test_vlm_reads_one_window_across_sources(tmp_path, monkeypatch):
    plugin = VLMPlugin()
    plugin._setting = FakeSettings(specs=_VLM_SETTINGS).get
    decoded = []

    def read_video(path, start, duration, *, offset, fps, ctx):
        decoded.append((path, start, duration, offset))
        for second in range(int(duration)):
            yield VideoFrame(np.zeros((12, 16), dtype=np.uint8), offset + second)

    monkeypatch.setattr("plugins.input.sources.read_video", read_video)
    manifest = {
        "parts": [
            {"path": "a", "start": 0, "end": 7, "media_start": 3},
            {"path": "b", "start": 7, "end": 23, "media_start": 5},
        ],
    }
    ctx = SimpleNamespace(is_cancelled=lambda: False)
    frames = plugin._frames(ctx, manifest, 0, 10)
    assert decoded == [("a", 3, 7, 0), ("b", 5, 3, 7)]
    assert [frame.timestamp for frame in frames] == list(range(10))


@pytest.mark.parametrize("cancelled", [False, True])
@user_context("u-alice")
def test_live_recording_persists_before_workspace_cleanup(
    tmp_path, monkeypatch, cancelled
):
    with StepWorkspace(tmp_path, "class", "prepare", "ingest") as workspace:
        event = CancellationEvent()
        ctx = StepContext(
            workspace.user_id,
            workspace.scope,
            "prepare",
            "ingest",
            "live_stream",
            workspace,
            GroupChannel(),
            event,
        )
        source = FFmpegSource(SourceSpec("live-url"), ctx, audio=False, video=False)

        def process(command):
            workspace.path("media/live.mkv").write_bytes(b"recording")
            if cancelled:
                event.set()
            return SimpleNamespace(wait=lambda: -9 if cancelled else 0)

        monkeypatch.setattr(source, "_process", process)
        source._record()
    assert (
        PhaseWorkspace(tmp_path, "class", "prepare")
        .resolve("media/live.mkv")
        .read_bytes()
        == b"recording"
    )


@user_context("u-alice")
def test_live_process_is_killed_when_phase_is_cancelled(tmp_path, monkeypatch):
    import io
    import threading

    started, killed = threading.Event(), threading.Event()
    process = SimpleNamespace(
        poll=lambda: 0 if killed.is_set() else None,
        kill=killed.set,
        stdout=io.BytesIO(),
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    event = CancellationEvent()
    ctx = StepContext(
        "u-alice",
        Scope(id="class"),
        "prepare",
        "ingest",
        "live_stream",
        None,
        GroupChannel(),
        event,
    )
    source = FFmpegSource(SourceSpec("live-url"), ctx, audio=False, video=False)

    def record():
        source._process(["ffmpeg"])
        started.set()
        assert killed.wait(2)

    monkeypatch.setattr(source, "_record", record)
    thread = threading.Thread(target=user_context("u-alice")(source.run))
    thread.start()
    try:
        assert started.wait(2)
        event.set()
        assert killed.wait(2)
    finally:
        event.set()
        thread.join(2)
    assert not thread.is_alive()


@pytest.mark.parametrize("limit", [1, 2, 12, 0])
def test_frame_sampling_bounds_memory_and_preserves_time_bins(limit):
    from core.media import FrameSampler

    sampler = FrameSampler(10, 30, limit, last_only=False)
    for index in range(80):
        sampler.add(10 + index / 4, index)
        assert len(sampler.frames) <= (limit if limit else index + 1)
    assert [value for _, value in sampler.frames] == (
        [int(np.ceil(index * 80 / limit)) for index in range(limit)]
        if limit
        else list(range(80))
    )


def test_last_frame_sampling_keeps_only_latest():
    from core.media import FrameSampler

    sampler = FrameSampler(0, 20, 12, last_only=True)
    for index in range(80):
        sampler.add(index / 4, index)
        assert sampler.frames == [(index / 4, index)]
