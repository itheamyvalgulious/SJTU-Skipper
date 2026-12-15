"""Trusted Manim CE layout primitives. No lesson content or animation templates."""

from manim import (
    DOWN,
    LEFT,
    RIGHT,
    MathTex,
    Tex,
    Text,
    VGroup,
    config,
)

BACKGROUND = "#0F1419"
FOREGROUND = WHITE = "#E8EDF2"
PRIMARY = BLUE = "#58C4DD"
RESULT = GREEN = TEAL = "#83C167"
FOCUS = YELLOW = "#FFFF00"
ERROR = RED = "#FC6255"
MUTED = GREY = GRAY = "#9AA5B1"
FRAME_WIDTH, FRAME_HEIGHT = 128 / 9, 8
# x, y, width, height; title 12%, subtitles 16%, with internal margins.
REGIONS = {
    "title": (0, 3.50, 12.8, 0.72),
    "body": (0, 0.16, 12.8, 5.30),
    "left": (-3.3, 0.16, 6.1, 5.30),
    "right": (3.3, 0.16, 6.1, 5.30),
}


def setup(scene, font="Noto Sans CJK SC"):
    """Call first in construct; a single palette and aspect ratio for every scene."""
    config.frame_width, config.frame_height = FRAME_WIDTH, FRAME_HEIGHT
    scene.camera.frame_width, scene.camera.frame_height = FRAME_WIDTH, FRAME_HEIGHT
    scene.camera.background_color = BACKGROUND
    Text.set_default(font=font, color=FOREGROUND, font_size=28)
    MathTex.set_default(color=FOREGROUND, font_size=36)
    Tex.set_default(color=FOREGROUND, font_size=36)


def fit(mob, width=12.8, height=5.3, min_scale=0.72):
    """Shrink only; fail clearly instead of making dense mathematics unreadable."""
    if width <= 0 or height <= 0 or not 0 < min_scale <= 1:
        raise ValueError("Layout dimensions and min_scale must be positive")
    factor = min(1, width / max(mob.width, 0.001), height / max(mob.height, 0.001))
    if factor < min_scale:
        raise ValueError(
            "Layout too dense: split the formula into lines or show it in steps; do not delete content"
        )
    return mob.scale(factor)


def row(*objects, width=12.8, gap=0.28):
    return fit(VGroup(*objects).arrange(RIGHT, buff=gap), width=width)


def stack(*objects, width=12.8, height=5.3, gap=0.32):
    return fit(
        VGroup(*objects).arrange(DOWN, aligned_edge=LEFT, buff=gap), width, height
    )


def labelled(label, value, width=6.1):
    """Put explanation above the complete formula, never beside a tall radical."""
    return stack(label, value, width=width, gap=0.24)


def place(mob, region="body"):
    x, y, width, height = REGIONS[region]
    return fit(mob, width, height).move_to([x, y, 0])


def title(text):
    return place(Text(text, font_size=30), "title")


def clear_body(scene, *keep):
    """Explicit section boundary cleanup, preserving only named top-level objects."""
    for mob in list(scene.mobjects):
        if not any(mob is retained for retained in keep):
            mob.clear_updaters()
            scene.remove(mob)


__all__ = [
    "BACKGROUND",
    "BLUE",
    "ERROR",
    "FOCUS",
    "FOREGROUND",
    "GRAY",
    "GREEN",
    "GREY",
    "MUTED",
    "PRIMARY",
    "RED",
    "RESULT",
    "TEAL",
    "WHITE",
    "YELLOW",
    "clear_body",
    "fit",
    "labelled",
    "place",
    "row",
    "setup",
    "stack",
    "title",
]
