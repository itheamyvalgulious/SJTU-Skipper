from __future__ import annotations

import json

import httpx2
import pytest

from benchmarks.notebench import (
    JudgeClient,
    NoteTriplet,
    evaluate_case,
    evaluate_l0,
    evaluate_l1,
    load_builtin_cases,
)


def test_l0_static_gate():
    clean = NoteTriplet(
        knowledge=(
            "# 完整笔记：知识\n\n"
            "## 一致收敛\n\n"
            "设函数列 $f_n$ 定义在区间 $D$ 上[^mtest-repair]．若满足\n\n"
            "$$\n"
            "\\lim_{n \\to \\infty} \\sup_{x \\in D} |f_n(x) - f(x)| = 0\n"
            "$$\n\n"
            "则称一致收敛．{+由柯西准则立得充分性+}．\n\n"
            "::: fill\n"
            "补充证明细节：对任意 $\\varepsilon > 0$ 取公共正整数 $N$．\n"
            ":::\n\n"
            "[^mtest-repair]: 原转写误作「判别发」，已据上下文更正．\n"
        ),
        gossip="# 完整笔记：闲话与分享\n\n深秋骑车注意添衣．\n",
        notice="# 完整笔记：通知\n\n- 周四提交作业．\n",
    )
    clean_report = evaluate_l0(clean, supplement_level="none")
    assert clean_report.passed is True
    assert clean_report.stc_errors == 0
    assert clean_report.score >= 0.95

    broken = NoteTriplet(
        knowledge=(
            "# 完整笔记：知识\n\n"
            "使用了禁止公式 \\[ x = 1 \\] 以及未闭合 $y = 2。\n\n"
            "$$\n"
            "a = 1\n\n"
            "b = 2\n"
            "$$\n\n"
            "嵌套标记 {+ 外层 {+ 内层 +} +}．引用孤立脚注 [^1] 与 [^missing]．\n\n"
            "::: extra\n"
            "违规课外延伸．\n"
            ":::\n\n"
            "[^1]: 数字编号脚注．\n"
            "[^unused]: 未被正文引用的脚注．\n"
        ),
        gossip="# 完整笔记：闲话与分享\n",
        notice="# 完整笔记：通知\n",
    )
    broken_report = evaluate_l0(broken, supplement_level="none")
    assert broken_report.passed is False
    assert len(broken_report.violations) >= 8
    assert broken_report.stc_errors >= 1


@pytest.mark.parametrize(
    "body, passed",
    [
        (r"$\lim_{h\to0+}f(h)$", True),
        ("$$\nx^{+}+y^{0+}\n$$", True),
        ("{+ $x^{0+}$ +}", True),
        (
            r"$F_{Y\mid X}(y\mid x)=\lim_{\varepsilon\to0+}P(Y\le y\mid x\le X\le x+\varepsilon)$",
            True,
        ),
        (r"\$5 $x^{+}$ and $z^{0+}$", True),
        (r"$x^{+}\$y^{0+}$", True),
        (r"$x^{+}$ {+ $x$ +} $z^{0+}$ +}", False),
        ("$$\nx^{0+}\n$$\n+}", False),
        ("{+ $x^{0+}$", False),
        ("$x^{0+}$ +}", False),
        ("$x^{0+}$ {+a {+b+} +}", False),
    ],
)
def test_math_markers(body, passed):
    notes = NoteTriplet("# x\n\n" + body, "# y", "# z")
    assert evaluate_l0(notes, supplement_level="extend").passed is passed


def test_supplement_scope():
    case = next(c for c in load_builtin_cases() if c.case_id == "topology_separation")
    assert case.baseline is not None
    assert evaluate_case(case, case.baseline).l0.passed
    assert not evaluate_l0(case.baseline, supplement_level="none").passed


def test_l1_and_l2_judges():
    cases = load_builtin_cases()
    assert len(cases) >= 2
    case = next(c for c in cases if c.case_id == "real_analysis_uniform_convergence")
    assert case.baseline is not None
    assert len(case.mock_learning) == 2

    def fake_l1(_messages):
        return json.dumps(
            {
                "aku_results": [
                    {
                        "id": "aku_uniform_def",
                        "covered": True,
                        "conditions_preserved": True,
                    },
                    {"id": "aku_m_test", "covered": True, "conditions_preserved": True},
                    # Covered theorem, but dropped finite closed interval condition!
                    {
                        "id": "aku_termwise_int",
                        "covered": True,
                        "conditions_preserved": False,
                    },
                    {
                        "id": "aku_example",
                        "covered": True,
                        "conditions_preserved": True,
                    },
                ],
                "repairs": [
                    {"id": "rep_asr_mtest", "fixed": True},
                    {"id": "rep_vlm_gap", "fixed": False},
                ],
                "faithfulness_score": 0.9,
                "hallucinations": [],
                "notice_and_routing_score": 1.0,
                "learning_adaptation_score": 0.95,
                "summary": "除逐项积分漏写有限闭区间外整体准确，且对分部积分做了合理精简．",
            },
            ensure_ascii=False,
        )

    l1 = evaluate_l1(case, case.baseline, fake_l1)
    assert l1.aku_recall == 1.0
    assert l1.condition_fidelity == 0.75
    assert l1.repair_accuracy == 0.5
    assert 0.80 <= l1.score <= 0.92


def test_published_runs(tmp_path):
    from benchmarks.notebench.runner import compare_runs

    a, b = tmp_path / "a", tmp_path / "b"
    for path in (a, b):
        path.mkdir()
        (path / "lecture_source.md").write_text("x")
        for name, content in NoteTriplet("# x\n\nx", "# y", "# z").files().items():
            (path / name).write_text(content)

    def compare(*votes):
        choices = iter(votes)

        def judge(messages):
            pick = next(choices)
            return json.dumps(
                dict.fromkeys(
                    (
                        "overall",
                        "correctness",
                        "coverage",
                        "provenance",
                        "teaching",
                        "clarity",
                    ),
                    pick,
                )
            )

        return compare_runs(
            a, b, generation_mode="default", supplement_level="none", complete_fn=judge
        )

    assert not compare()["passed"]
    (b / "note_notice.md").write_text("# z\n\nz")
    assert compare("A", "B")["passed"]
    assert compare("B", "A")["l2"]["winner"] == "baseline"
    assert not compare("A", "A")["passed"]
    assert not compare("A", "tie")["passed"]
    (a / "note_knowledge.md").write_text("::: extra\nx\n:::")
    assert not compare("A", "B")["passed"]
    (a / "lecture_source.md").write_text("y")
    with pytest.raises(ValueError):
        compare()
    (a / "lecture_source.md").write_text("x")
    (a / "note_notice.md").unlink()
    with pytest.raises(FileNotFoundError):
        compare()


def test_judge_client_and_orchestrator(monkeypatch):
    cases = load_builtin_cases()
    case = cases[0]
    seen_headers = {}
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        seen_headers.update(dict(request.headers))
        if calls > 1:
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "correctness": "tie",
                                        "coverage": "tie",
                                        "provenance": "tie",
                                        "teaching": "tie",
                                        "clarity": "tie",
                                        "overall": "tie",
                                        "rationale": "旗鼓相当．",
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        return httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "aku_results": [
                                        {
                                            "id": u.id,
                                            "covered": True,
                                            "conditions_preserved": True,
                                        }
                                        for u in case.checklist.core_units
                                    ],
                                    "repairs": [
                                        {"id": r.id, "fixed": True}
                                        for r in case.checklist.corrupted_repairs
                                    ],
                                    "faithfulness_score": 1.0,
                                    "hallucinations": [],
                                    "notice_and_routing_score": 1.0,
                                    "learning_adaptation_score": 1.0,
                                    "summary": "满分通过．",
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = JudgeClient(
        base_url="https://models.sjtu.edu.cn/api/v1",
        api_key="test-key",
        model="deepseek-chat",
        transport=httpx2.MockTransport(handler),
    )
    try:
        assert case.baseline is not None
        result = evaluate_case(
            case, NoteTriplet("# x", "# y", "# z"), complete_fn=client.complete
        )
    finally:
        client.close()

    assert "google-agent" in seen_headers.get("user-agent", "").lower()
    assert calls == 3
    assert result.l1 is not None and result.l1.score == 1.0
    assert result.l2 is not None and result.l2.winner == "tie"
    assert 0.85 <= result.overall_score <= 1.0
