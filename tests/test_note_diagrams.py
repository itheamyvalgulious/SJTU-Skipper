from __future__ import annotations

import base64
import json
import wave
from fractions import Fraction
from io import BytesIO

import av
import pytest
from PIL import Image

from core.class_material import render
from core.context import user_context
from core.lecture import source_id
from core.scheduler import FileSpec, GroupChannel, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from core.video_frames import nearest_frame, video_frame_tool
from plugins.input.plugin import InputPlugin
from plugins.notes.frames import frame_extension
from tests.support import FakeSettings, plugin_context


@pytest.fixture
def media(tmp_path):
    ctx = plugin_context(tmp_path, "input", services={"settings": FakeSettings()})
    from types import SimpleNamespace

    ctx.permissions = SimpleNamespace(
        can=lambda uid, key: uid == "student" and key == "input.media.read"
    )
    plugin = InputPlugin()
    plugin.setup(ctx)
    try:
        yield ctx.require("input")
    finally:
        plugin.teardown()


def _meta(tmp_path, **values):
    path = tmp_path / "users/student/classes/lecture/meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"class_id": "lecture", **values}), encoding="utf-8")


def _source(tmp_path, pipeline):
    path = tmp_path / "users/student/classes/lecture/phases/prepare/visual.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"start": 59.5, "end": 60.75, "text": "图示：两圆相交"}) + "\n"
    )
    reads = (FileSpec(phase="prepare", path="visual.jsonl"),)
    with StepWorkspace(tmp_path, "lecture", "note", "source", reads) as workspace:
        pipeline._source(
            StepContext(
                workspace.user_id,
                workspace.scope,
                "note",
                "source",
                "source",
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
        )
        return workspace.path("lecture_source.md").read_text()


@user_context("student")
def test_recording_windows(tmp_path, note_env, media):
    pipeline, ctx, _, _ = note_env
    original = _source(tmp_path, pipeline)
    assert original == "[59.500s] 板书增量\n图示：两圆相交\n"
    ctx.services.register("input", media)
    assert _source(tmp_path, pipeline) == original
    parts = [{"start": 0, "end": 60}, {"start": 60, "end": 90}]
    _meta(tmp_path, parts=parts)
    source = _source(tmp_path, pipeline)
    assert "[59.500s] [视频 1：[59500, 60000) ms] [视频 2：[0, 750) ms]" in source
    point = {"start": 60, "stream": "visual", "text": "A"}
    assert render([point], parts=parts) == "[60.000s] [视频 2：0 ms] 板书增量\nA\n"
    other = [dict(point, start=90), dict(point, stream="transcript")]
    assert render(other, parts=parts) == render(other)


def _video(path, start=0):
    with av.open(str(path), "w", format="matroska") as container:
        stream = container.add_stream("ffv1", rate=25)
        stream.cctx.width, stream.cctx.height = 48, 32
        stream.cctx.pix_fmt = "bgr0"
        stream.cctx.time_base = Fraction(1, 1000)
        for pts, color in [(0, "red"), (40, "lime"), (120, "blue")]:
            frame = av.VideoFrame.from_image(Image.new("RGB", (48, 32), color))
            frame.time_base = Fraction(1, 1000)
            frame.pts = start + pts
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return path


def _call(handler, **params):
    return handler({"class_id": "lecture", "parameters": params})


def test_frame_time_on_timeline(tmp_path):
    video = _video(tmp_path / "colors.mkv", start=2000)
    tool = video_frame_tool(
        lambda call, number, timestamp: (video, timestamp - 1235, 1235),
        description="Read the nearest frame.",
    )
    result = _call(tool.handler, video_number=1, timestamp_ms=1315)
    assert result["details"] == {"video_number": 1, "timestamp_ms": 1275}
    assert "1275 ms" in result["content"][0]["text"]
    for number in (True, 1.0):
        assert _call(tool.handler, video_number=number, timestamp_ms=1315)["isError"]


@user_context("student")
def test_nearest_frame_by_pts(tmp_path, note_env, media):
    _, ctx, agent, _ = note_env
    ctx.services.register("input", media)
    handler = agent.extensions["frames"].tools[0].handler
    uploads = tmp_path / "users/student/uploads"
    uploads.mkdir(parents=True)
    video = _video(uploads / "colors.mkv")
    _meta(tmp_path, sources=["missing", str(video)])
    for timestamp, actual, color in [
        (0, 0, (255, 0, 0)),
        (79, 40, (0, 255, 0)),
        (80, 40, (0, 255, 0)),
        (81, 120, (0, 0, 255)),
        (159, 120, (0, 0, 255)),
    ]:
        result = _call(handler, video_number=2, timestamp_ms=timestamp)
        assert result["details"] == {"video_number": 2, "timestamp_ms": actual}
        _, image = result["content"]
        assert image["type"] == "image" and image["mimeType"] == "image/png"
        with Image.open(BytesIO(base64.b64decode(image["data"], validate=True))) as png:
            assert png.format == "PNG" and png.size == (48, 32)
            assert png.getpixel((24, 16)) == color
    for params in [
        {"video_number": 2, "timestamp_ms": 160},
        {"video_number": 3, "timestamp_ms": 0},
        {"video_number": 0, "timestamp_ms": 0},
        {"video_number": 2, "timestamp_ms": -1},
        {"video_number": 2, "timestamp_ms": False},
        {"video_number": 2, "timestamp_ms": 0.0},
        {"video_number": 2},
        {"video_number": 2, "timestamp_ms": 0, "path": str(video)},
        {"video_number": 2, "timestamp_ms": 0, "class_id": "other"},
    ]:
        assert _call(handler, **params)["isError"]


@user_context("student")
def test_cache_and_nonzero_start(tmp_path, media):
    url = "https://example.invalid/recording"
    _meta(tmp_path, videos=["video-id"], sources=[url])
    path = (
        tmp_path
        / "users/student/classes/lecture/phases/prepare/media"
        / f"{source_id('video-id')}.bin"
    )
    path.parent.mkdir(parents=True)
    partial = _video(path.with_suffix(".bin.part"), start=2000)
    with pytest.raises(FileNotFoundError):
        media.recording_path("lecture", 1)
    partial.rename(path)
    assert nearest_frame(media.recording_path("lecture", 1), 81)[0] == 120
    with pytest.raises(ValueError):
        nearest_frame(path, 160)


@user_context("student")
def test_live_requires_archive(tmp_path, note_env, media):
    pipeline, ctx, _, _ = note_env
    handler = frame_extension(ctx).tools[0].handler
    args = {"video_number": 1, "timestamp_ms": 40}
    assert _call(handler, **args)["isError"]
    ctx.services.register("input", media)
    _meta(tmp_path, mode="live", sources=["https://example.invalid/live"])
    assert _call(handler, **args)["isError"]
    assert " ms" not in _source(tmp_path, pipeline)
    archive = tmp_path / "users/student/classes/lecture/phases/prepare/media/live.mkv"
    archive.parent.mkdir(parents=True)
    _video(archive)
    assert _call(handler, **args)["details"]["timestamp_ms"] == 40
    assert handler({"parameters": args})["isError"]
    assert _call(handler, video_number=2, timestamp_ms=0)["isError"]
    assert "[视频 1：[59500, 60750) ms]" in _source(tmp_path, pipeline)


@user_context("student")
def test_no_video_track_or_bad_media(tmp_path, media):
    path = tmp_path / "users/student/uploads/audio.wav"
    path.parent.mkdir(parents=True)
    _meta(tmp_path, sources=[str(path)])
    ctx = plugin_context(tmp_path, "notes", services={"input": media})
    handler = frame_extension(ctx).tools[0].handler
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(1600))
    for data in (path.read_bytes(), b"invalid"):
        path.write_bytes(data)
        result = _call(handler, video_number=1, timestamp_ms=0)
        assert result["isError"] and all(
            item["type"] == "text" for item in result["content"]
        )
