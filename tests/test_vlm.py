from __future__ import annotations

import numpy as np
import pytest

from core.context import user_context
from plugins.vlm.fusion import fuse_frames
from plugins.vlm.plugin import VideoFrame
from plugins.vlm.prompts import (
    collapse_repetitions,
    is_trivial_board_text,
)

WIDTH = 640
HEIGHT = 360


def _synthetic_frame(lines: bool = True, black: bool = False) -> np.ndarray:
    if black:
        return np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    arr = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    if lines:
        arr[100, 50:200] = 220
        arr[200, 100:300] = 200
        for i in range(50):
            y = 150 + i
            x = 400 + i
            if y < HEIGHT and x < WIDTH:
                arr[y, x] = 255
    return arr


def _make_frames(n: int) -> list[VideoFrame]:
    image = _synthetic_frame()
    return [VideoFrame(image, float(i)) for i in range(n)]


class TestFusion:
    @pytest.mark.parametrize("count", [0, 1, 2])
    def test_requires_three_frames(self, count):
        with pytest.raises(ValueError):
            fuse_frames(_make_frames(count))

    def test_crop_reduces_size(self):
        cropped = fuse_frames(_make_frames(3), crop=(0.2, 0.2, 0.8, 0.8), align=False)
        assert cropped.shape == (216, 384)

    def test_max_width_resizes(self):
        result = fuse_frames(_make_frames(3), max_width=320, align=False)
        assert result.shape == (180, 320)

    def test_max_width_zero_keeps_original(self):
        result = fuse_frames(_make_frames(3), max_width=0, align=False)
        assert result.shape == (HEIGHT, WIDTH)

    def test_black_frames_yield_dark_output(self):
        arr = _synthetic_frame(lines=False, black=True)
        frames = [VideoFrame(arr, float(i)) for i in range(3)]
        result = fuse_frames(frames, align=False)
        assert result.max() < 30


class TestPrompts:
    def test_collapse_repeated_display_math(self):
        block = "$$\nT_m = \tilde{Q}_m^T A \tilde{Q}_m\n$$"
        text = "**02:28-02:46**\n\n" + "\n\n".join([block] * 8)
        out = collapse_repetitions(text)
        assert out == "**02:28-02:46**\n\n" + block

    def test_collapse_repeated_formula_group(self):
        group = "$$\nA = B\n$$\n\n$$\nB = C\n$$"
        text = "\n\n".join([group] * 5)
        out = collapse_repetitions(text)
        assert out == group

    def test_collapse_keeps_non_repeated_content(self):
        text = "$$\nA = B\n$$\n\n$$\nC = D\n$$\n\n$$\nA = B\n$$"
        assert collapse_repetitions(text) == text


class TestTrivialBoardText:
    def test_empty_marker_requires_exact_match(self):
        assert is_trivial_board_text("<NO_CHANGE>")
        assert not is_trivial_board_text("<NO_CHANGE>\n$x=1$")

    def test_single_placeholder_is_trivial(self):
        assert is_trivial_board_text("![手绘示意图：复平面上的积分路径与区域]()")

    def test_multiple_placeholders_are_trivial(self):
        assert is_trivial_board_text("![图1]()\n![图2]()\n![区域示意图]()")

    def test_placeholder_with_surrounding_whitespace(self):
        assert is_trivial_board_text("\n  ![示意图]()\n\n")

    def test_text_with_placeholder_nontrivial(self):
        assert not is_trivial_board_text(
            "定理 1：设 $f$ 在 $D$ 上全纯。\n![区域示意图]()"
        )

    def test_latex_with_placeholder_nontrivial(self):
        assert not is_trivial_board_text(
            "$$\n\\int_{\\gamma} f(z) dz = 0\n$$\n\n![积分路径]()"
        )

    def test_plain_text_is_not_trivial(self):
        assert not is_trivial_board_text("设 $x \\in X$ 为拓扑空间中的点。")

    def test_empty_string_is_trivial(self):
        assert is_trivial_board_text("")
        assert is_trivial_board_text("   \n  ")


@pytest.mark.parametrize(
    "response,expected",
    [
        ({"content": "A theorem", "finish_reason": "stop"}, "A theorem"),
        ({"content": "![示意图]()", "finish_reason": "stop"}, ""),
        ({"content": "图示：两圆相交", "finish_reason": "stop"}, "图示：两圆相交"),
        ({"content": "<NO_CHANGE>", "finish_reason": "stop"}, ""),
        ({"content": "Truncated", "finish_reason": "length"}, ""),
        ({"error": "Provider failed"}, ""),
        (
            {
                "error": {"code": "thinking_loop", "message": "Repeated reasoning"},
                "content": "Partial theorem",
                "finish_reason": "length",
            },
            "",
        ),
        ({"error": {"code": "token_limit", "message": "Limit reached"}}, ""),
        ({"error": {"code": "transient_provider", "message": "Unavailable"}}, ""),
        ({"error": {"code": "other", "message": "Unknown error"}}, ""),
    ],
)
@user_context("student")
def test_recognition_publishes_only_complete_nonblank_output(
    tmp_path, response, expected
):
    from core.class_material import read_log
    from core.scheduler import GroupChannel, StepContext, StepWorkspace
    from core.scheduler.models import CancellationEvent
    from plugins.vlm.board import BoardStore
    from plugins.vlm.plugin import VLMPlugin
    from tests.support import FakeLLM, FakeSettings, plugin_context

    llm = FakeLLM([response])
    plugin = VLMPlugin()
    plugin.setup(
        plugin_context(
            tmp_path,
            "vlm",
            services={"settings": FakeSettings({"vlm.fusion": False}), "llm": llm},
            llm=llm,
        )
    )
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm-0000") as workspace:
            ctx = StepContext(
                workspace.user_id,
                workspace.scope,
                "prepare",
                "vlm-0000",
                "vlm-0000",
                workspace,
                GroupChannel(),
                CancellationEvent(),
            )
            frames = [VideoFrame(_synthetic_frame(), 0)]
            result = plugin._recognize(ctx, 0, 1, frames, BoardStore())
            assert [row["text"] for row in result] == ([expected] if expected else [])
            if result:
                assert workspace.path(result[0]["image_path"]).is_file()
            if expected.startswith("图示："):
                (row,) = result
                changed = dict(row, start=2, end=3, text=expected + "，标出交点 A")
                merged = plugin.merge_records([row, dict(row, start=1, end=2), changed])
                plugin._write(ctx, "visual.jsonl", merged, notify=False)
                assert read_log(workspace.path("visual.jsonl")) == [row, changed]
        assert plugin._requests == set()
    finally:
        plugin.teardown()
