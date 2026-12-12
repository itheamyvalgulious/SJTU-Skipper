from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

from config import load_config
from core.agent_types import IPCMethod
from core.plugin import Plugin
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace
from plugins.notes import NotesPlugin
from plugins.notes.prompts import SYSTEM, VISUAL_ONLY_NOTICE
from plugins.notes.v2_pipeline import DRAFT_PROMPT, check_marker_syntax
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin


class _ScriptedPipelineBackend(Plugin):
    """Provides both `llm` (role-routed GENERATE) and `agent` (`draft` & `edit` workspace writer) plus `learning`."""

    id = "llm"
    provides = ("llm",)

    def __init__(self, *, review_passes: bool = True) -> None:
        self.review_passes = review_passes
        self.generate_calls: list[dict] = []
        self.agent_runs: list[tuple[str, str]] = []
        self._lock = threading.Lock()
        self._roles: dict[str, dict] = {}

    def setup(self, ctx) -> None:
        ctx.register_service("llm", self._llm_facade())

    def _llm_facade(self):
        parent = self

        class Facade:
            def register_role(self, owner, role, title, *, input=("text",)):
                parent._roles[role] = {"id": role, "title": title, "input": list(input)}

            def unregister_roles(self, owner):
                pass

            def list_roles(self):
                return list(parent._roles.values())

            def cancel(self, req_id):
                return {}

            def close(self):
                pass

            def call(self, method: IPCMethod, **params):
                assert method == IPCMethod.GENERATE
                role = params["role"]
                user_msg = params["messages"][0]["content"]
                with parent._lock:
                    parent.generate_calls.append(
                        {
                            "role": role,
                            "system": params.get("system_prompt", ""),
                            "prompt": user_msg,
                        }
                    )
                if role == "note_writer":
                    # Outline step: emit 6 blocks spanning all 4 categories so window_size=2 yields 3 windows with -3..+3 overlap!
                    outline = {
                        "blocks": [
                            {
                                "block_id": "b01",
                                "kind": "theorem",
                                "section": "一致收敛",
                                "title": "一致收敛定义",
                                "span": "0s-60s",
                                "summary": "定义一致收敛",
                            },
                            {
                                "block_id": "b02",
                                "kind": "remark",
                                "section": "一致收敛",
                                "title": "几何直观评注",
                                "span": "60s-120s",
                                "summary": "epsilon 带状邻域",
                            },
                            {
                                "block_id": "b03",
                                "kind": "theorem",
                                "section": "一致收敛与连续性",
                                "title": "极限函数连续性定理",
                                "span": "120s-200s",
                                "summary": "连续函数列一致收敛则极限连续",
                            },
                            {
                                "block_id": "b04",
                                "kind": "proof",
                                "section": "一致收敛与连续性",
                                "title": "三分 epsilon 证明",
                                "span": "200s-300s",
                                "summary": "三角不等式拆三项",
                            },
                            {
                                "block_id": "b05",
                                "kind": "example",
                                "section": "典型例题",
                                "title": "幂函数列 x^n 分析",
                                "span": "300s-400s",
                                "summary": "[0,1] 上逐点收敛但非一致收敛",
                            },
                            {
                                "block_id": "b06",
                                "kind": "remark",
                                "section": "课程小结",
                                "title": "交换极限顺序条件",
                                "span": "400s-480s",
                                "summary": "一致收敛是充分非必要条件",
                            },
                        ],
                        "gossip_items": [],
                        "notice_items": ["周五交第四章习题"],
                    }
                    return {"content": json.dumps(outline, ensure_ascii=False), "finish_reason": "stop"}

                if role == "supplement_assess":
                    # Only emit supplements for window containing b03/b04 to test both fill and extra!
                    if '"b03"' in user_msg or "[b03]" in user_msg:
                        return {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "block_id": "b04",
                                            "anchor": "由三角不等式",
                                            "rule": "推导跳步与前置补齐",
                                            "type": "fill",
                                            "title": "三角不等式中间项展开",
                                            "reason": "板书跳过了三项拆分不等式且学情显示三角不等式薄弱",
                                            "instruction": "写出 |f(x)-f(x_0)| <= |f(x)-f_n(x)| + |f_n(x)-f_n(x_0)| + |f_n(x_0)-f(x_0)|",
                                        },
                                        {
                                            "block_id": "b03",
                                            "anchor": "",
                                            "rule": "反例",
                                            "type": "extra",
                                            "title": "去掉一致收敛条件后的不连续极限",
                                            "reason": "补充点态收敛不保连续性的标准反例",
                                            "instruction": "简述 f_n(x)=x^n 在 [0,1] 上点态收敛到不连续函数",
                                        },
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                            "finish_reason": "stop",
                        }
                    return {"content": '{"items": []}', "finish_reason": "stop"}

                if role == "supplement_write":
                    if "`type`: fill" in user_msg:
                        return {
                            "content": json.dumps(
                                {
                                    "mode": "block",
                                    "title": "三项拆分推导",
                                    "anchor": "",
                                    "content": "对任意 $x$，拆分为 $|f(x)-f(x_0)| \\le |f(x)-f_n(x)| + |f_n(x)-f_n(x_0)| + |f_n(x_0)-f(x_0)| < \\varepsilon$．",
                                },
                                ensure_ascii=False,
                            ),
                            "finish_reason": "stop",
                        }
                    return {
                        "content": json.dumps(
                            {
                                "mode": "block",
                                "title": "点态收敛不保连续性",
                                "anchor": "",
                                "content": "若仅有逐点收敛，取 $f_n(x)=x^n$（$x \\in [0,1]$），极限函数在 $x=1$ 处间断．",
                            },
                            ensure_ascii=False,
                        ),
                        "finish_reason": "stop",
                    }

                if role == "note_review":
                    if parent.review_passes:
                        return {
                            "content": json.dumps(
                                {"passed": True, "summary": "全文准确且标记完整", "issues": []},
                                ensure_ascii=False,
                            ),
                            "finish_reason": "stop",
                        }
                    return {
                        "content": json.dumps(
                            {
                                "passed": False,
                                "summary": "定理前提需明确定义域非空",
                                "issues": [
                                    {
                                        "severity": "P1",
                                        "file_path": "note_knowledge.md",
                                        "location": "b03 极限函数连续性定理",
                                        "problem": "未注明度量空间子集 E 非空",
                                        "fix": "在定理陈述中补充非空集合 E",
                                    }
                                ],
                            },
                            ensure_ascii=False,
                        ),
                        "finish_reason": "stop",
                    }

                raise AssertionError(f"Unexpected role: {role}")

        return Facade()


class _ScriptedAgentAndLearningPlugin(Plugin):
    id = "agent"
    requires = ("settings",)
    provides = ("agent", "learning")

    def __init__(self, backend: _ScriptedPipelineBackend) -> None:
        self.backend = backend
        self._sessions: dict[str, dict] = {}
        self.learning_queries: list[str] = []

    def setup(self, ctx) -> None:
        ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=4)
        ctx.register_service(
            "agent",
            SimpleNamespace(
                create_session=self.create_session,
                run=self.run,
                close=self.close,
                cancel=self.cancel,
            ),
        )
        ctx.register_service(
            "learning",
            SimpleNamespace(search=self.learning_search),
        )

    def learning_search(self, query: str, *, keywords=(), limit: int = 5):
        self.learning_queries.append(query)
        return [
            {
                "topic": "三角不等式放缩",
                "level": "unfamiliar",
                "evidence": "上次测验漏掉中间项",
            }
        ]

    def create_session(self, **kwargs):
        sid = f"sess-{len(self._sessions) + 1}"
        self._sessions[sid] = kwargs
        return SimpleNamespace(id=sid)

    def run(self, session_id: str, prompt: str, on_event=None):
        info = self._sessions[session_id]
        step_id = info.get("meta", {}).get("step_id", "")
        ws = info["workspace"]
        self.backend.agent_runs.append((step_id, prompt))

        if step_id == "draft":
            draft_md = (
                "# 完整笔记：知识\n\n"
                "## 一致收敛\n\n"
                '<!-- skipper:block id="b01" kind="theorem" -->\n'
                "### 一致收敛定义\n函数列 $(f_n)$ 在 $E$ 上一致收敛于 $f$．\n"
                "<!-- /skipper:block -->\n\n"
                '<!-- skipper:block id="b02" kind="remark" -->\n'
                "### 几何直观评注\n图像落在 $f$ 的 $\\varepsilon$-带内．\n"
                "<!-- /skipper:block -->\n\n"
                "## 一致收敛与连续性\n\n"
                '<!-- skipper:block id="b03" kind="theorem" -->\n'
                "### 极限函数连续性定理\n连续函数列一致收敛则极限函数连续．\n"
                "<!-- /skipper:block -->\n\n"
                '<!-- skipper:block id="b04" kind="proof" -->\n'
                "### 三分 epsilon 证明\n由三角不等式可得结论成立．\n"
                "<!-- /skipper:block -->\n\n"
                '<!-- skipper:block id="b05" kind="example" -->\n'
                "### 幂函数列分析\n考察 $x^n$ 在 $[0,1]$ 上的收敛性．\n"
                "<!-- /skipper:block -->\n\n"
                '<!-- skipper:block id="b06" kind="remark" -->\n'
                "### 交换极限顺序条件\n一致收敛是交换极限的充分条件．\n"
                "<!-- /skipper:block -->\n"
            )
            ws.write("note_knowledge.md", draft_md)
            ws.write("note_gossip.md", "# 完整笔记：闲话与分享\n\n")
            ws.write("note_notice.md", "# 完整笔记：通知\n\n- 周五交第四章习题．\n")
        elif step_id == "edit":
            current = ws.text("note_knowledge.md")
            revised = current.replace(
                "连续函数列一致收敛则极限函数连续",
                "设 $E$ 非空，连续函数列在 $E$ 上一致收敛则极限函数连续",
            )
            ws.write("note_knowledge.md", revised)
        return SimpleNamespace(error=None, review_passed=True)

    def close(self, session_id: str):
        pass

    def cancel(self, session_id: str):
        pass


def _seed_prepare_phase(tmp_path: Path, rt, class_id: str = "lec-v2") -> None:
    prep = PhaseWorkspace(tmp_path, class_id, "prepare")
    src = prep.resolve("transcript.jsonl")
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(
        json.dumps({"start": 0, "end": 30, "text": "今天讲函数列一致收敛定理与证明"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    rt.scheduler.create_phase(class_id, "prepare", ())


def test_7step_pipeline_review_pass_skips_edit_and_enforces_overlap_and_learning(
    tmp_path: Path,
) -> None:
    backend = _ScriptedPipelineBackend(review_passes=True)
    agent_plugin = _ScriptedAgentAndLearningPlugin(backend)
    rt = build_runtime(
        load_config(data_dir=tmp_path),
        plugins=[SettingsPlugin(), backend, agent_plugin, ReaderPlugin(), NotesPlugin()],
    )
    _seed_prepare_phase(tmp_path, rt, "lec-pass")
    done = threading.Event()

    def on_sched(event):
        for p in event.get("state", {}).get("phases", []):
            if p.get("class_id") == "lec-pass" and p.get("phase") == "note" and p.get("state") == "completed":
                done.set()

    rt.bus.on("scheduler.updated", on_sched)
    rt.start()
    try:
        # Non-supplementing prompts never teach or forbid ::: fill / ::: extra / {+...+} syntax
        for prompt_text in (SYSTEM, VISUAL_ONLY_NOTICE, DRAFT_PROMPT):
            assert "::: fill" not in prompt_text
            assert "::: extra" not in prompt_text
            assert "{+" not in prompt_text

        rt.services.require("settings").set_many(
            {
                "notes.assess_window_blocks": 2,
                "notes.review_enabled": True,
            }
        )
        rt.services.require("notes").generate("lec-pass")
        assert done.wait(5.0), "7-step note pipeline did not finish"

        # 1. Verify all 7 pipeline nodes exist and `edit` was SKIPPED when review passed!
        note_phase = next(
            p for p in rt.scheduler.snapshot().phases if p.class_id == "lec-pass" and p.phase == "note"
        )
        assert [g.id for g in note_phase.groups] == [
            "source",
            "outline",
            "draft",
            "assess",
            "supplement",
            "review",
            "edit",
        ]
        pipeline_meta = {n["id"]: n for n in note_phase.meta["pipeline"]}
        assert [n["id"] for n in note_phase.meta["pipeline"]] == [
            "source",
            "outline",
            "draft",
            "assess",
            "supplement",
            "review",
            "edit",
        ]
        assert pipeline_meta["source"]["state"] == "completed"
        assert pipeline_meta["outline"]["state"] == "completed"
        assert pipeline_meta["draft"]["state"] == "completed"
        assert pipeline_meta["assess"]["state"] == "completed"
        assert pipeline_meta["assess"]["completed"] == 3
        assert pipeline_meta["assess"]["total"] == 3
        assert pipeline_meta["supplement"]["state"] == "completed"
        assert pipeline_meta["supplement"]["completed"] == 2
        assert pipeline_meta["supplement"]["total"] == 2
        assert pipeline_meta["review"]["state"] == "completed"
        assert pipeline_meta["edit"]["state"] == "skipped"
        assert [step for step, _ in backend.agent_runs] == ["draft"]

        # 2. Verify outline.json & outline.md persisted 4 block kinds
        note_ws = PhaseWorkspace(tmp_path, "lec-pass", "note")
        outline_data = json.loads(note_ws.resolve("outline.json").read_text("utf-8"))
        assert {b["kind"] for b in outline_data["blocks"]} == {
            "theorem",
            "remark",
            "proof",
            "example",
        }
        assert note_ws.resolve("outline.md").is_file()
        assert note_ws.resolve("draft_knowledge.md").is_file()

        # 3. Verify -3..+3 overlap context & learning mastery pre-injection in assess + supplement
        assert len(agent_plugin.learning_queries) == 3
        assess_calls = [c for c in backend.generate_calls if c["role"] == "supplement_assess"]
        assert len(assess_calls) == 3
        mid_window_prompt = next(c["prompt"] for c in assess_calls if "['b03', 'b04']" in c["prompt"])
        assert "[b01]" in mid_window_prompt and "[b02]" in mid_window_prompt  # preceding overlap
        assert "[b05]" in mid_window_prompt and "[b06]" in mid_window_prompt  # following overlap
        assert "三角不等式放缩" in mid_window_prompt  # pre-injected learning mastery

        sup_calls = [c for c in backend.generate_calls if c["role"] == "supplement_write"]
        assert len(sup_calls) == 2
        b04_sup_prompt = next(c["prompt"] for c in sup_calls if "`block_id`: b04" in c["prompt"])
        # Target b04 must carry preceding 3 blocks (b01, b02, b03) and following blocks (b05, b06)!
        for neighbor in ("[b01]", "[b02]", "[b03]", "[b05]", "[b06]"):
            assert neighbor in b04_sup_prompt

        # 4. Verify assembled final note_knowledge.md contains ::: fill and titled ::: extra with valid syntax
        final_md = note_ws.resolve("note_knowledge.md").read_text("utf-8")
        assert "::: fill\n" in final_md
        assert "::: extra 反例：" in final_md
        assert "skipper:block" not in final_md
        assert check_marker_syntax(final_md) == []
    finally:
        rt.stop()


def test_7step_pipeline_review_fail_runs_single_round_edit(
    tmp_path: Path,
) -> None:
    backend = _ScriptedPipelineBackend(review_passes=False)
    agent_plugin = _ScriptedAgentAndLearningPlugin(backend)
    rt = build_runtime(
        load_config(data_dir=tmp_path),
        plugins=[SettingsPlugin(), backend, agent_plugin, ReaderPlugin(), NotesPlugin()],
    )
    _seed_prepare_phase(tmp_path, rt, "lec-fail")
    done_fail = threading.Event()

    def on_sched(event):
        for p in event.get("state", {}).get("phases", []):
            if p.get("phase") == "note" and p.get("state") == "completed":
                if p.get("class_id") == "lec-fail":
                    done_fail.set()

    rt.bus.on("scheduler.updated", on_sched)
    rt.start()
    try:
        # Review fails -> single-round edit fixes the issue without looping back to review
        rt.services.require("settings").set_many(
            {
                "notes.review_enabled": True,
            }
        )
        rt.services.require("notes").generate("lec-fail")
        assert done_fail.wait(5.0)

        note_phase = next(
            p for p in rt.scheduler.snapshot().phases if p.class_id == "lec-fail" and p.phase == "note"
        )
        pipeline_meta = {n["id"]: n for n in note_phase.meta["pipeline"]}
        assert pipeline_meta["review"]["state"] == "completed"
        assert pipeline_meta["edit"]["state"] == "completed", pipeline_meta["edit"]
        assert [step for step, _ in backend.agent_runs] == ["draft", "edit"]
        # Reviewer ran strictly ONCE (no rollback loop!)
        assert sum(1 for c in backend.generate_calls if c["role"] == "note_review") == 1
        edited_md = (
            PhaseWorkspace(tmp_path, "lec-fail", "note")
            .resolve("note_knowledge.md")
            .read_text("utf-8")
        )
        assert "设 $E$ 非空" in edited_md
    finally:
        rt.stop()


def test_custom_supplement_rules_assembled_and_disabled_skipped(tmp_path: Path) -> None:
    backend = _ScriptedPipelineBackend(review_passes=True)
    agent_plugin = _ScriptedAgentAndLearningPlugin(backend)
    rt = build_runtime(
        load_config(data_dir=tmp_path),
        plugins=[SettingsPlugin(), backend, agent_plugin, ReaderPlugin(), NotesPlugin()],
    )
    _seed_prepare_phase(tmp_path, rt, "lec-custom")
    _seed_prepare_phase(tmp_path, rt, "lec-empty")
    done_custom = threading.Event()
    done_empty = threading.Event()

    def on_sched(event):
        for p in event.get("state", {}).get("phases", []):
            if p.get("phase") == "note" and p.get("state") == "completed":
                if p.get("class_id") == "lec-custom":
                    done_custom.set()
                elif p.get("class_id") == "lec-empty":
                    done_empty.set()

    rt.bus.on("scheduler.updated", on_sched)
    rt.start()
    try:
        # 1. Custom rule table: enable only `反例` and a custom `fill` rule, disable `直观解释`
        rt.services.require("settings").set_many(
            {
                "notes.assess_window_blocks": 4,
                "notes.review_enabled": False,
                "notes.supplement_rules": [
                    {
                        "name": "推导跳步与前置补齐",
                        "type": "fill",
                        "condition": "缺少关键中间推导步骤",
                        "content": "补全跳步细节",
                        "enabled": True,
                    },
                    {
                        "name": "反例",
                        "type": "extra",
                        "condition": "存在可构造的边界反例",
                        "content": "构造边界反例",
                        "enabled": True,
                    },
                    {
                        "name": "直观解释",
                        "type": "extra",
                        "condition": "概念较抽象",
                        "content": "给出几何图像",
                        "enabled": False,
                    },
                ],
            }
        )
        rt.services.require("notes").generate("lec-custom")
        assert done_custom.wait(5.0)
        assess_calls = [c for c in backend.generate_calls if c["role"] == "supplement_assess"]
        assert assess_calls
        sys_text = assess_calls[0]["system"]
        assert "推导跳步与前置补齐" in sys_text
        assert "构造边界反例" in sys_text
        assert "直观解释" not in sys_text

        # 2. All rules disabled -> assess skips LLM calls completely
        backend.generate_calls.clear()
        rt.services.require("settings").set_many(
            {
                "notes.supplement_rules": [
                    {
                        "name": "反例",
                        "type": "extra",
                        "condition": "存在边界反例",
                        "content": "给出反例",
                        "enabled": False,
                    }
                ],
            }
        )
        rt.services.require("notes").generate("lec-empty")
        assert done_empty.wait(5.0)
        assert not [c for c in backend.generate_calls if c["role"] == "supplement_assess"]
        assert not [c for c in backend.generate_calls if c["role"] == "supplement_write"]
    finally:
        rt.stop()
