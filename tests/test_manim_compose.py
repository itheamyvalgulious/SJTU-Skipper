import json
import subprocess
from concurrent.futures import CancelledError

import pytest

from core.scheduler import CancellationEvent, Scope, StepContext
from plugins.manim.lecture_video.acceptance import check_video
from plugins.manim.lecture_video.compose import compose, section_cues


@pytest.fixture
def ctx():
    return StepContext(
        user_id="u-manim",
        scope=Scope(id="current"),
        phase="manim",
        step_id="generate",
        group_id="generate",
        workspace=None,
        channel=None,
        cancel_event=CancellationEvent(),
    )


def _clip(path, color, frames, *, size="160x90", rate="10"):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={size}:r={rate}",
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )


def _metadata(folder, *names):
    path = folder / "GeneratedScene.json"
    rows = [{"name": "autocreated", "video": None}]
    rows.extend(
        {"name": f"S{i:02}", "video": name, "duration": 123}
        for i, name in enumerate(names, 1)
    )
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_video_and_webvtt_follow_storyboard(tmp_path, ctx):
    # Create the last scene first. Both the scene and section filenames sort backwards.
    last = tmp_path / "a"
    first = tmp_path / "z's clips"
    last.mkdir()
    first.mkdir()
    _clip(last / "a.mp4", "blue", 4)
    _clip(first / "b.mp4", "lime", 3)
    _clip(first / "z.mp4", "red", 2)
    second_scene = section_cues(
        _metadata(last, "a.mp4"), [{"id": "S01", "screen": r"$x^2$"}], ctx=ctx
    )
    first_scene = section_cues(
        _metadata(first, "z.mp4", "b.mp4"),
        [
            {"id": "S01", "screen": r"$\alpha$ < x & y"},
            {"id": "S02", "screen": "a --> b\n\nline 2"},
        ],
        ctx=ctx,
    )
    assert [(c["start"], c["end"]) for c in second_scene] == [(0, 0.4)]
    assert [(c["start"], c["end"]) for c in first_scene] == [(0, 0.2), (0.2, 0.5)]
    out = tmp_path / "output"
    compose(first_scene + second_scene, out, ctx=ctx)
    warnings = check_video(out, ctx=ctx)
    assert len(warnings) == 1  # A short video is usable.
    assert {p.name for p in out.iterdir()} == {"video.mp4", "subtitles.vtt"}
    assert (out / "subtitles.vtt").read_text(encoding="utf-8") == (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:00.200\nα &lt; x &amp; y\n\n"
        "00:00:00.200 --> 00:00:00.500\na --&gt; b\nline 2\n\n"
        "00:00:00.500 --> 00:00:00.900\n$x^2$\n"
    )
    measured = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "frame=pts_time:stream=duration",
            "-of",
            "json",
            str(out / "video.mp4"),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    timing = json.loads(measured.stdout)
    assert float(timing["streams"][0]["duration"]) == pytest.approx(0.9)
    assert [float(frame["pts_time"]) for frame in timing["frames"]] == pytest.approx(
        [i / 10 for i in range(9)]
    )
    # Decode all frames, not just the stream header or the first section.
    pixels = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(out / "video.mp4"),
            "-vf",
            "scale=1:1",
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=15,
    ).stdout
    colors = [rgb.index(max(rgb)) for rgb in zip(*[iter(pixels)] * 3, strict=True)]
    assert colors == [0] * 2 + [1] * 3 + [2] * 4


def test_mixed_frame_rates(tmp_path, ctx):
    _clip(tmp_path / "a.mp4", "red", 60, rate="60")
    _clip(tmp_path / "b.mp4", "blue", 10, rate="10")
    cues = section_cues(
        _metadata(tmp_path, "a.mp4", "b.mp4"),
        [{"id": "S01", "screen": "A"}, {"id": "S02", "screen": "B"}],
    )
    out = tmp_path / "output"
    compose(cues, out, ctx=ctx)
    check_video(out, ctx=ctx)
    frames = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=nb_frames",
            "-of",
            "csv=p=0",
            str(out / "video.mp4"),
        ]
    )
    assert int(frames) == 120


def test_target_duration(tmp_path, ctx):
    # Two sparsely sampled frames cover 200 seconds without a long render.
    _clip(tmp_path / "video.mp4", "red", 2, rate="1/100")
    (tmp_path / "subtitles.vtt").write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:03:20.000\ncaption\n", encoding="utf-8"
    )
    assert check_video(tmp_path, ctx=ctx) == []


def test_invalid_webvtt(tmp_path, ctx):
    _clip(tmp_path / "video.mp4", "blue", 10)
    first = "00:00:00.000 --> 00:00:00.500\nfirst\n\n"
    second = "00:00:00.500 --> 00:00:01.000\nsecond\n"
    for body in (
        "",
        first.replace(".000", ",000") + second,
        first.replace(".000", ".001") + second,
        first + second.replace(".500", ".501"),
        first + second.replace(".500", ".499"),
        first + "00:00:00.500 --> 00:00:00.500\nzero\n\n" + second,
        first + second.replace("second", ""),
        first + "malformed\n\n" + second,
        first,
    ):
        (tmp_path / "subtitles.vtt").write_text("WEBVTT\n\n" + body, encoding="utf-8")
        with pytest.raises(ValueError):
            check_video(tmp_path, ctx=ctx)


@pytest.mark.parametrize("failure", ["aspect", "payload", "container"])
def test_invalid_video(tmp_path, ctx, failure):
    video = tmp_path / "video.mp4"
    _clip(video, "blue", 10, size="160x120" if failure == "aspect" else "160x90")
    (tmp_path / "subtitles.vtt").write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\ncaption\n", encoding="utf-8"
    )
    if failure == "payload":
        # Keep the MP4 sample table intact. Probing succeeds but decoding must fail.
        data = bytearray(video.read_bytes())
        start = data.index(b"mdat") - 4
        end = start + int.from_bytes(data[start : start + 4], "big")
        data[start + 8 : end] = bytes(end - start - 8)
        video.write_bytes(data)
        cues = section_cues(
            _metadata(tmp_path, video.name), [{"id": "S01", "screen": "x"}]
        )
        assert cues[0]["end"] == 1
    elif failure == "container":
        video.write_bytes(b"not a video")
    with pytest.raises(ValueError):
        check_video(tmp_path, ctx=ctx)


def test_reject_missing_or_reordered_sections(tmp_path):
    metadata = _metadata(tmp_path, "a.mp4", "b.mp4")
    sections = [{"id": "S01", "screen": "a"}, {"id": "S02", "screen": "b"}]
    for wrong in (sections[:1], sections[::-1]):
        with pytest.raises(ValueError):
            section_cues(metadata, wrong)


def test_cancel_before_composition(tmp_path, ctx):
    _clip(tmp_path / "a.mp4", "blue", 2)
    cues = section_cues(_metadata(tmp_path, "a.mp4"), [{"id": "S01", "screen": "x"}])
    ctx.cancel_event.set()
    out = tmp_path / "output"
    with pytest.raises(CancelledError):
        compose(cues, out, ctx=ctx)
    assert not (out / "video.mp4").exists()
    assert not (out / "subtitles.vtt").exists()
