from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.context import user_classes_dir
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from tests.support import TEST_MASTER_KEY, seed_authenticated_client


def _make_notes_client(tmp_path: Path) -> tuple[TestClient, object, str]:
    cfg = AppConfig(
        data_dir=tmp_path,
        master_key=TEST_MASTER_KEY,
        cookie_secure=False,
        enable_stt=False,
        enable_vlm=False,
        enable_semester=False,
        enable_notes=True,
        enable_input=True,
    )
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    app = create_app(rt)
    client = TestClient(app, base_url="https://testserver")
    uid = seed_authenticated_client(rt, client, user_id="u-notes")
    return client, rt, uid


def test_note_step_outputs_published_draft_and_validation(tmp_path: Path) -> None:
    client, rt, uid = _make_notes_client(tmp_path)
    class_id = "cls-7step"
    try:
        rt.central_db.register_scope(uid, "class", class_id, {"title": "测试课程"})
        pub_dir = user_classes_dir(tmp_path, uid) / class_id / "phases" / "note"
        pub_dir.mkdir(parents=True, exist_ok=True)

        # 1. Pending/missing step returns available=False
        empty_resp = client.get(f"/api/notes/{class_id}/steps/outline")
        assert empty_resp.status_code == 200
        assert empty_resp.json()["available"] is False
        assert empty_resp.json()["state"] == "pending"

        # 2. Invalid step id returns 400
        bad_resp = client.get(f"/api/notes/{class_id}/steps/unknown_step")
        assert bad_resp.status_code == 400

        # 3. Draft output in tmp/<uid>/class/<class_id>/note/<step>-... is readable while generating
        draft_dir = tmp_path / "tmp" / uid / "class" / class_id / "note" / "outline-123"
        draft_dir.mkdir(parents=True, exist_ok=True)
        (draft_dir / "outline.md").write_text("# 草稿大纲\n\n- 单元 1", encoding="utf-8")
        draft_resp = client.get(f"/api/notes/{class_id}/steps/outline")
        assert draft_resp.status_code == 200
        draft_data = draft_resp.json()
        assert draft_data["available"] is True
        assert draft_data["is_draft"] is True
        assert "草稿大纲" in draft_data["markdown"]

        # 4. Published files for all 7 steps
        (pub_dir / "source_meta.json").write_text(
            json.dumps({"visual_only": False, "duration": 120}, ensure_ascii=False),
            encoding="utf-8",
        )
        (pub_dir / "lecture_source.md").write_text(
            "# 原始课堂记录\n\n[00:01] 老师讲了极限定义。", encoding="utf-8"
        )
        (pub_dir / "outline.md").write_text("# 课堂笔记四分类大纲\n\n- b01 极限定义", encoding="utf-8")
        (pub_dir / "draft_knowledge.md").write_text(
            '<!-- skipper:block id="b01" kind="theorem" -->\n## 极限定义\n初稿正文。\n<!-- /skipper:block -->',
            encoding="utf-8",
        )
        (pub_dir / "assessments.json").write_text(
            json.dumps(
                [
                    {
                        "item_id": "sup_01",
                        "block_id": "b01",
                        "rule": "推导跳步与前置补齐",
                        "type": "fill",
                        "title": "补齐 epsilon-delta 逻辑",
                        "anchor": "初稿正文。",
                        "reason": "缺少量词说明",
                        "instruction": "补充量词顺序解释",
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pub_dir / "supplements.json").write_text(
            json.dumps(
                [
                    {
                        "item_id": "sup_01",
                        "block_id": "b01",
                        "mode": "block",
                        "anchor": "初稿正文。",
                        "rendered": "::: fill\n先给定 $\\varepsilon > 0$。\n:::",
                        "empty": False,
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pub_dir / "review_report.json").write_text(
            json.dumps(
                {
                    "passed": False,
                    "summary": "发现 1 处符号表述可更精确",
                    "issues": [
                        {
                            "severity": "major",
                            "location": "极限定义",
                            "description": "缺少 N 的存在性说明",
                            "fix_instruction": "补充存在正整数 N",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pub_dir / "edit_summary.json").write_text(
            json.dumps(
                {
                    "skipped": False,
                    "edited": True,
                    "fixed_count": 1,
                    "summary": "已完成单轮定点修订（修复 1 项问题）",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pub_dir / "note_knowledge.md").write_text(
            "# 知识\n\n## 极限定义\n修订后最终正文。", encoding="utf-8"
        )

        expected_snippets = {
            "source": "老师讲了极限定义",
            "outline": "四分类大纲",
            "draft": "初稿正文",
            "assess": "推导跳步与前置补齐",
            "supplement": "先给定",
            "review": "缺少 N 的存在性说明",
            "edit": "修订后最终正文",
        }
        for step_id, snippet in expected_snippets.items():
            resp = client.get(f"/api/notes/{class_id}/steps/{step_id}")
            assert resp.status_code == 200
            data = resp.json()
            assert data["available"] is True
            assert data["is_draft"] is False
            assert snippet in data["markdown"]
            if step_id == "draft":
                assert "skipper:block" not in data["markdown"]
    finally:
        rt.stop()
