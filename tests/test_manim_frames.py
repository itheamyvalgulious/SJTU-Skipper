from pathlib import Path

import pytest

from plugins.manim.lecture_video.frames import resolve_preview


@pytest.fixture
def cues():
    return [
        {"path": Path("first.mp4"), "start": 0, "end": 1.2346},
        {"path": Path("second.mp4"), "start": 1.2346, "end": 2.4692},
    ]


@pytest.mark.parametrize(
    "timestamp, filename, local_ms, start_ms",
    [
        (0, "first.mp4", 0, 0),
        (1234, "first.mp4", 1234, 0),
        (1235, "second.mp4", 0, 1235),
        (2468, "second.mp4", 1233, 1235),
    ],
)
def test_preview_section(cues, timestamp, filename, local_ms, start_ms):
    assert resolve_preview(cues, 1, timestamp) == (Path(filename), local_ms, start_ms)


@pytest.mark.parametrize(
    "number, timestamp", [(0, 0), (2, 0), (1, -1), (1, 2469), (1, 3000)]
)
def test_preview_out_of_range(cues, number, timestamp):
    with pytest.raises(ValueError):
        resolve_preview(cues, number, timestamp)
