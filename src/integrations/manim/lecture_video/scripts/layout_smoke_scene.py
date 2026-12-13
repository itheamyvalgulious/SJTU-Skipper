"""Deterministic layout test, not a generated lesson. Run only in render sandbox."""

from lecture_layout import RESULT, clear_body, fit, labelled, place, setup, stack, title
from manim import FadeIn, MathTex, Rectangle, Scene, Text


class GeneratedScene(Scene):
    def construct(self):
        setup(self, font="Noto Sans CJK SC")
        heading = title("布局验收：中文、长公式与标签")
        a = MathTex("A_k", color=RESULT)
        b = MathTex(r"\operatorname{rank}(A_k)\le k", color=RESULT)
        labels = place(stack(a, b, width=6.1), "left")
        assert a.get_bottom()[1] > b.get_top()[1] + 0.1
        description = Text("F 范数误差：")
        formula = MathTex(r"\sqrt{\sum_{i=k+1}^{n}\sigma_i^2}", color=RESULT)
        pair = place(labelled(description, formula), "right")
        assert description.get_bottom()[1] > formula.get_top()[1] + 0.1
        assert labels.get_bottom()[1] > -2.72 and pair.get_bottom()[1] > -2.72
        assert heading.get_bottom()[1] > max(labels.get_top()[1], pair.get_top()[1])
        self.next_section("B01")
        self.play(FadeIn(heading), FadeIn(labels), FadeIn(pair), run_time=1)
        self.wait(2)
        clear_body(self, heading)
        assert len(self.mobjects) == 1 and self.mobjects[0] is heading
        line1 = MathTex(r"\min_{\operatorname{rank}(Z)\le k}\|A-Z\|_F")
        line2 = MathTex(r"=\|A-A_k\|_F=\sqrt{\sum_{i=k+1}^{n}\sigma_i^2}")
        lines = place(stack(line1, line2, width=10, gap=0.5))
        assert line1.get_bottom()[1] > line2.get_top()[1] + 0.1
        assert lines.width <= 10.01 and lines.get_bottom()[1] > -2.72
        try:
            fit(Rectangle(width=30, height=6), width=1)
        except ValueError:
            pass
        else:
            raise AssertionError(
                "Dense layout must not silently shrink to unreadable text"
            )
        self.next_section("B02")
        self.play(FadeIn(lines), run_time=1)
        self.wait(2)
        print(
            "LAYOUT_SMOKE_PASS: palette, spacing, safe area, wrapping, cleanup, density guard"
        )
