from __future__ import annotations

import io
import json
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from api.server import create_app
from config import AppConfig
from core.context import user_context
from core.permissions import Decision
from core.plugin import Plugin
from core.runtime import build_runtime
from core.scheduler import PhaseWorkspace, Scope
from plugins.input import InputPlugin
from plugins.notes import NotesPlugin
from plugins.prepare import PreparePlugin
from plugins.reader import ReaderPlugin
from plugins.semester import SemesterPlugin
from plugins.semester.plugin import extract_material_text
from plugins.settings import SettingsPlugin
from tests.support import seed_authenticated_client


def _make_simple_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _SemesterTestLLMAndAgent(Plugin):
    """Provides `llm` role registry for semester plugin tests."""

    id = "llm"
    provides = ("llm",)

    def __init__(self) -> None:
        self._roles: dict[str, dict] = {}

    def setup(self, ctx) -> None:
        parent = self

        class Facade:
            def register_role(
                self,
                owner,
                role,
                title,
                *,
                input=("text",),
                default_selector="@default",
            ):
                parent._roles[role] = {
                    "id": role,
                    "title": title,
                    "input": list(input),
                    "default_selector": default_selector,
                }

            def unregister_roles(self, owner):
                pass

            def list_roles(self):
                return list(parent._roles.values())

            def cancel(self, req_id):
                return {}

            def close(self):
                pass

        ctx.register_service("llm", Facade())


class _SemesterAgentBridge(Plugin):
    id = "agent"
    requires = ("settings", "llm")
    provides = ("agent",)

    def __init__(self) -> None:
        self._tools: dict[str, object] = {}
        self._sessions: dict[str, dict] = {}
        self.session_history: list[dict] = []

    def setup(self, ctx) -> None:
        ctx.scheduler.register_pool(self.id, "llm", "LLM", default_limit=4)
        ctx.register_service(
            "agent",
            SimpleNamespace(
                register_extension=self.register_extension,
                unregister_extensions=self.unregister_extensions,
                create_session=self.create_session,
                run=self.run,
                close=lambda sid: None,
                cancel=lambda sid: None,
            ),
        )

    def register_extension(self, owner, extension):
        for tool in extension.tools:
            self._tools[tool.name] = tool

    def unregister_extensions(self, owner):
        self._tools.clear()

    def create_session(self, name, **kwargs):
        sid = f"sem-sess-{len(self._sessions) + 1}"
        record = {"id": sid, "name": name, **kwargs}
        self._sessions[sid] = record
        self.session_history.append(record)
        return SimpleNamespace(id=sid)

    def run(self, session_id, prompt, on_event=None):
        info = self._sessions[session_id]
        ws = info["workspace"]
        manifest_md = ws.text("sources_manifest.md")
        info["captured_names"] = ws.names
        info["captured_readonly"] = ws.readonly
        info["captured_texts"] = {name: ws.text(name) for name in ws.names}
        ws.write(
            "note_semester_review.md",
            f"# 学期复习总纲\n\n## 一、级数一致收敛判别体系\n\n### 资料清单核对\n\n{manifest_md[:400]}\n",
        )
        return SimpleNamespace(error=None, review_passed=True)


def test_semester_review_reuses_materials(tmp_path: Path, monkeypatch) -> None:
    llm_backend = _SemesterTestLLMAndAgent()
    agent_bridge = _SemesterAgentBridge()
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        initial_llm_credits=10_000,
    )
    rt = build_runtime(
        cfg,
        plugins=[
            SettingsPlugin(),
            llm_backend,
            agent_bridge,
            ReaderPlugin(),
            NotesPlugin(),
            InputPlugin(),
            PreparePlugin(),
            SemesterPlugin(),
        ],
    )
    rt.start()
    try:
        app = create_app(rt)
        with TestClient(app) as client:
            uid = seed_authenticated_client(
                rt, client, user_id="u-sem", canvas_user_id="80001", login_id="sem_user"
            )
            with user_context(uid):
                rt.services.require("settings").set("notes.review_enabled", True)

            course_id = "MATH-2026"
            cls_root = tmp_path / "users" / uid / "classes"

            # Class 1: has full published note_knowledge.md
            (cls_root / "lec-full").mkdir(parents=True, exist_ok=True)
            (cls_root / "lec-full" / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": "lec-full",
                        "course_id": course_id,
                        "title": "第1讲 级数基础",
                    }
                ),
                encoding="utf-8",
            )
            full_note_p = PhaseWorkspace(
                tmp_path, "lec-full", "note", user_id=uid
            ).resolve("note_knowledge.md")
            full_note_p.parent.mkdir(parents=True, exist_ok=True)
            full_note_p.write_text(
                "# 完整笔记：知识\n\n柯西收敛原理．\n", encoding="utf-8"
            )

            # Class 2: lacks notes, has raw transcript.jsonl (used by `recall` subagent!)
            (cls_root / "lec-raw").mkdir(parents=True, exist_ok=True)
            (cls_root / "lec-raw" / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": "lec-raw",
                        "course_id": course_id,
                        "title": "第2讲 阿贝尔判别法",
                    }
                ),
                encoding="utf-8",
            )
            raw_p = PhaseWorkspace(tmp_path, "lec-raw", "prepare", user_id=uid).resolve(
                "transcript.jsonl"
            )
            raw_p.parent.mkdir(parents=True, exist_ok=True)
            raw_p.write_text(
                json.dumps(
                    {
                        "start": 5,
                        "end": 20,
                        "text": "板书定理：b_n(x) 单调且一致有界 |b_n(x)|<=M",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            # Class 3: completely missing material -> must auto-trigger start_class(cid, auto_note=False) + await!
            (cls_root / "lec-missing").mkdir(parents=True, exist_ok=True)
            (cls_root / "lec-missing" / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": "lec-missing",
                        "course_id": course_id,
                        "title": "第3讲 缺源课次",
                    }
                ),
                encoding="utf-8",
            )
            auto_prepare_calls: list[tuple[str, bool]] = []
            prepare = rt.services.require("prepare")

            def fake_start_class(cid: str, auto_note: bool = True):
                auto_prepare_calls.append((cid, auto_note))
                # Schedule a prepare phase that even fails, proving `await` does NOT cascade failure to semester review!
                rt.scheduler.create_phase(
                    Scope(kind="class", id=cid),
                    "prepare",
                    (),
                    user_id=uid,
                )
                return {"ok": True}

            monkeypatch.setattr(prepare, "start_class", fake_start_class)

            # 1. Upload .md material (>32k chars to verify zero truncation) and reject invalid formats
            long_md = (
                "# 考试大纲\n"
                + ("重点考察一致收敛与阿贝尔判别法。\n" * 2000)
                + "\nTAIL_MARKER_UNTRUNCATED\n"
            )
            up_md = client.post(
                f"/api/courses/{course_id}/materials",
                files={
                    "file": (
                        "syllabus.md",
                        long_md.encode("utf-8"),
                        "text/markdown",
                    )
                },
            )
            assert up_md.status_code == 200, up_md.text
            mat_id = up_md.json()["material"]["id"]

            bad_ext = client.post(
                f"/api/courses/{course_id}/materials",
                files={"file": ("virus.exe", b"binary", "application/octet-stream")},
            )
            assert bad_ext.status_code == 400

            # Verify blank PDF cleanly rejects empty extracted text
            blank_pdf = client.post(
                f"/api/courses/{course_id}/materials",
                files={
                    "file": ("blank.pdf", _make_simple_pdf_bytes(), "application/pdf")
                },
            )
            assert blank_pdf.status_code == 400

            mats = client.get(f"/api/courses/{course_id}/materials").json()["materials"]
            assert len(mats) == 1 and mats[0]["id"] == mat_id

            # 2. Trigger course-level semester review!
            done = threading.Event()

            def on_sched(event):
                for p in event.get("state", {}).get("phases", []):
                    if (
                        p.get("user_id") == uid
                        and p.get("phase") == "semester"
                        and p.get("state") == "completed"
                    ):
                        done.set()

            rt.bus.on("scheduler.updated", on_sched)
            before = rt.permissions.matrix()["roles"]
            denied = {
                **before,
                "user": {**before["user"], "prepare.run": Decision.DENY},
            }
            rt.permissions.update(before, denied)
            blocked = client.post(f"/api/courses/{course_id}/semester-review", json={})
            assert blocked.status_code == 403
            assert not auto_prepare_calls
            rt.permissions.update(denied, before)
            trig = client.post(f"/api/courses/{course_id}/semester-review", json={})
            assert trig.status_code == 200, trig.text
            assert trig.json()["auto_prepared_classes"] == ["lec-missing"]
            assert auto_prepare_calls == [("lec-missing", False)]
            assert done.wait(5.0), "Semester review phase did not finish"

            # Verify NO `recall` extension/tool; all sources mounted directly without truncation; OMP subagent enabled
            assert "recall" not in agent_bridge._tools
            assert len(agent_bridge.session_history) == 1
            sess = agent_bridge.session_history[0]
            assert "recall" not in sess["tools"]
            assert "spawn_subagent" in sess["system_prompt"]
            assert sess["meta"]["assistant"]["role"] == "semester_assistant"
            assert sess["meta"]["assistant"]["limit"] >= 1
            names = sess["captured_names"]
            readonly = sess["captured_readonly"]
            texts = sess["captured_texts"]
            assert "sources_manifest.md" in names
            assert "classes/lec-full/note_knowledge.md" in names
            assert "classes/lec-raw/raw_log.md" in names
            assert "materials/syllabus.md" in names
            assert "TAIL_MARKER_UNTRUNCATED" in texts["materials/syllabus.md"]
            assert "materials/syllabus.md" in readonly
            assert "note_semester_review.md" not in readonly

            # Read published course-level `note_semester_review.md` via `/api/reader` with `scope_kind=course`!
            docs_resp = client.get(
                f"/api/reader/documents/{course_id}", params={"scope_kind": "course"}
            )
            assert docs_resp.status_code == 200
            assert any(
                d["path"] == "note_semester_review.md"
                for d in docs_resp.json()["published"]
            )
            content_resp = client.get(
                "/api/reader/content",
                params={
                    "class_id": course_id,
                    "scope_kind": "course",
                    "source_kind": "published",
                    "phase": "semester",
                    "path": "note_semester_review.md",
                },
            )
            assert content_resp.status_code == 200
            assert "classes/lec-full/note_knowledge.md" in content_resp.json()["markdown"]

            # 3. Re-run semester review and verify uploaded material survives phase rebuild outside `phases/`
            done.clear()
            trig2 = client.post(f"/api/courses/{course_id}/semester-review", json={})
            assert trig2.status_code == 200
            assert done.wait(5.0)
            assert len(agent_bridge.session_history) == 2
            # Uploaded material survived phase rebuild outside `phases/`!
            assert (
                len(
                    client.get(f"/api/courses/{course_id}/materials").json()[
                        "materials"
                    ]
                )
                == 1
            )

            # Delete material
            assert (
                client.delete(
                    f"/api/courses/{course_id}/materials/{mat_id}"
                ).status_code
                == 200
            )
            assert (
                client.get(f"/api/courses/{course_id}/materials").json()["materials"]
                == []
            )
    finally:
        rt.stop()


def _make_pptx_bytes(slides: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for idx, text in enumerate(slides, start=1):
            xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
                "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml.encode("utf-8"))
    return buf.getvalue()


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    body = "".join(
        f"<w:p><w:r><w:t>{para}</w:t></w:r></w:p>" for para in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def test_extract_pptx_and_docx_materials() -> None:
    pptx_text = extract_material_text(
        "slides.pptx", _make_pptx_bytes(["第一章 极限定义", "第二章 连续性"])
    )
    assert "### Slide 1" in pptx_text
    assert "第一章 极限定义" in pptx_text
    assert "### Slide 2" in pptx_text
    assert "第二章 连续性" in pptx_text

    docx_text = extract_material_text(
        "outline.docx", _make_docx_bytes(["期中后重点", "一致收敛判别法"])
    )
    assert "期中后重点" in docx_text
    assert "一致收敛判别法" in docx_text


def test_canvas_sync_date_filter_and_course_name(tmp_path: Path, monkeypatch) -> None:
    llm_backend = _SemesterTestLLMAndAgent()
    agent_bridge = _SemesterAgentBridge()
    cfg = AppConfig(
        data_dir=tmp_path,
        cookie_secure=False,
        initial_llm_credits=10_000,
    )
    rt = build_runtime(
        cfg,
        plugins=[
            SettingsPlugin(),
            llm_backend,
            agent_bridge,
            ReaderPlugin(),
            NotesPlugin(),
            InputPlugin(),
            PreparePlugin(),
            SemesterPlugin(),
        ],
    )
    rt.start()
    try:
        app = create_app(rt)
        with TestClient(app) as client:
            uid = seed_authenticated_client(
                rt, client, user_id="u-sem2", canvas_user_id="80002", login_id="sem2"
            )
            with user_context(uid):
                rt.services.require("settings").set("notes.review_enabled", True)

            course_id = "85421"
            course_name = "高等数学"
            rt.central_db.register_scope(
                uid, "course", course_id, {"name": course_name}
            )

            cls_root = tmp_path / "users" / uid / "classes"
            early_cid = "85421-20260915-0800"
            mid_cid = "85421-20261110-0800"
            late_cid = "85421-20261201-0800"

            # Early class (before date range) - no notes; must NOT be auto-prepared or extracted
            (cls_root / early_cid).mkdir(parents=True, exist_ok=True)
            (cls_root / early_cid / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": early_cid,
                        "course_id": course_id,
                        "title": "第1讲 极限基础",
                    }
                ),
                encoding="utf-8",
            )

            # Mid class (in range) - has raw transcript
            (cls_root / mid_cid).mkdir(parents=True, exist_ok=True)
            (cls_root / mid_cid / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": mid_cid,
                        "course_id": course_id,
                        "title": "第8讲 级数判别",
                    }
                ),
                encoding="utf-8",
            )
            raw_p = PhaseWorkspace(tmp_path, mid_cid, "prepare", user_id=uid).resolve(
                "transcript.jsonl"
            )
            raw_p.parent.mkdir(parents=True, exist_ok=True)
            raw_p.write_text(
                json.dumps(
                    {"start": 5, "end": 20, "text": "阿贝尔判别法条件"},
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            # Late class (in range) - has full note
            (cls_root / late_cid).mkdir(parents=True, exist_ok=True)
            (cls_root / late_cid / "meta.json").write_text(
                json.dumps(
                    {
                        "class_id": late_cid,
                        "course_id": course_id,
                        "title": "第12讲 傅里叶级数",
                    }
                ),
                encoding="utf-8",
            )
            late_note = PhaseWorkspace(tmp_path, late_cid, "note", user_id=uid).resolve(
                "note_knowledge.md"
            )
            late_note.parent.mkdir(parents=True, exist_ok=True)
            late_note.write_text("# 傅里叶级数\n\n周期展开公式．\n", encoding="utf-8")

            auto_prepare_calls: list[str] = []
            monkeypatch.setattr(
                rt.services.require("prepare"),
                "start_class",
                lambda cid, auto_note=True: auto_prepare_calls.append(cid) or {"ok": True},
            )

            # Mock Canvas file listing & download on InputService
            input_svc = rt.services.require("input")
            remote_state = {
                "updated_at": "2026-11-20T10:00:00Z",
                "slides_text": "第一版 PPT 内容",
            }

            def fake_list_course_files(cid: str):
                assert cid == course_id
                return [
                    {
                        "id": 101,
                        "name": "lecture8.pptx",
                        "path": "课件/lecture8.pptx",
                        "updated_at": remote_state["updated_at"],
                        "locked": False,
                        "downloadable": True,
                    },
                    {
                        "id": 102,
                        "name": "recording.mp4",
                        "path": "录屏/recording.mp4",
                        "updated_at": "2026-11-20T10:00:00Z",
                        "locked": False,
                        "downloadable": True,
                    },
                    {
                        "id": 103,
                        "name": "secret.md",
                        "path": "secret.md",
                        "updated_at": "2026-11-20T10:00:00Z",
                        "locked": True,
                        "downloadable": True,
                    },
                ]

            def fake_download_course_files(
                cid: str, output_dir: Path | str, *, force: bool = False, file_ids=None
            ):
                out = Path(output_dir)
                out.mkdir(parents=True, exist_ok=True)
                wanted = set(file_ids or [])
                records = []
                if 101 in wanted:
                    fp = out / "lecture8.pptx"
                    fp.write_bytes(_make_pptx_bytes([remote_state["slides_text"]]))
                    records.append(
                        {
                            "id": 101,
                            "name": "lecture8.pptx",
                            "canvas_path": "课件/lecture8.pptx",
                            "path": str(fp),
                            "status": "downloaded",
                            "message": "",
                        }
                    )
                return {"files": records}

            monkeypatch.setattr(input_svc, "has_canvas_token", lambda: True)
            monkeypatch.setattr(input_svc, "list_course_files", fake_list_course_files)
            monkeypatch.setattr(
                input_svc, "download_course_files", fake_download_course_files
            )
            monkeypatch.setattr(
                input_svc, "get_course_classes", lambda cid: {"tree": [], "errors": []}
            )

            # Bootstrap exposes course name
            boot = client.get("/api/bootstrap")
            assert boot.status_code == 200
            assert {"course_id": course_id, "name": course_name} in boot.json()[
                "courses"
            ]

            # Status returns course_name, canvas_sync_available, and dated classes
            st_resp = client.get(f"/api/courses/{course_id}/semester-review")
            assert st_resp.status_code == 200
            st_data = st_resp.json()
            assert st_data["course_name"] == course_name
            assert st_data["canvas_sync_available"] is True
            assert [c["date"] for c in st_data["classes"]] == [
                {"year": 2026, "month": 9, "day": 15},
                {"year": 2026, "month": 11, "day": 10},
                {"year": 2026, "month": 12, "day": 1},
            ]

            # Manual Canvas sync imports .pptx, ignores .mp4 & locked file
            sync1 = client.post(
                f"/api/courses/{course_id}/materials/sync-canvas", json={}
            )
            assert sync1.status_code == 200, sync1.text
            assert sync1.json()["imported"] == 1
            assert sync1.json()["skipped"] == 0
            assert len(sync1.json()["materials"]) == 1
            assert sync1.json()["materials"][0]["source"] == "canvas"

            # CentralDB preserved course name even after register_scope from SemesterPlugin
            scopes = rt.central_db.list_scopes(uid, scope_kind="course")
            assert any(
                s["scope_id"] == course_id and s["meta"].get("name") == course_name
                for s in scopes
            )

            # Second sync skips duplicate
            sync2 = client.post(
                f"/api/courses/{course_id}/materials/sync-canvas", json={}
            )
            assert sync2.status_code == 200
            assert sync2.json()["imported"] == 0
            assert sync2.json()["skipped"] == 1

            # Update remote timestamp -> re-imports cleanly
            remote_state["updated_at"] = "2026-11-25T10:00:00Z"
            remote_state["slides_text"] = "更新后的 PPT 内容"

            # Invalid date range rejected with 400
            bad_date = client.post(
                f"/api/courses/{course_id}/semester-review",
                json={"start_date": "2026-12-01", "end_date": "2026-11-01"},
            )
            assert bad_date.status_code == 400

            # Trigger semester review for second half of semester with auto_sync_canvas=True
            done = threading.Event()

            def on_sched(event):
                for p in event.get("state", {}).get("phases", []):
                    if (
                        p.get("user_id") == uid
                        and p.get("scope", {}).get("id") == course_id
                        and p.get("phase") == "semester"
                        and p.get("state") == "completed"
                    ):
                        done.set()

            rt.bus.on("scheduler.updated", on_sched)
            trig = client.post(
                f"/api/courses/{course_id}/semester-review",
                json={
                    "start_date": "2026-11-01",
                    "end_date": "2026-12-31",
                    "auto_sync_canvas": True,
                },
            )
            assert trig.status_code == 200, trig.text
            trig_data = trig.json()
            assert trig_data["course_name"] == course_name
            assert trig_data["canvas_sync"]["imported"] == 1
            assert course_name in trig_data["phase"]["meta"]["title"]
            assert course_id not in trig_data["phase"]["meta"]["title"]
            assert trig_data["phase"]["meta"]["class_ids"] == [mid_cid, late_cid]
            assert trig_data["phase"]["meta"]["start_date"] == {
                "year": 2026,
                "month": 11,
                "day": 1,
            }
            assert trig_data["phase"]["meta"]["end_date"] == {
                "year": 2026,
                "month": 12,
                "day": 31,
            }
            assert auto_prepare_calls == []
            assert done.wait(5.0), "Semester review phase did not finish"

            # Only 2 in-range classes + 1 updated Canvas slide mounted in workspace (early class excluded)
            assert len(agent_bridge.session_history) == 1
            sess = agent_bridge.session_history[0]
            names = sess["captured_names"]
            assert f"classes/{mid_cid}/raw_log.md" in names
            assert f"classes/{late_cid}/note_knowledge.md" in names
            assert "materials/lecture8.md" in names
            assert all(early_cid not in name for name in names)

            manifest_md = sess["captured_texts"]["sources_manifest.md"]
            assert course_name in manifest_md
            assert "2026-11-01 ~ 2026-12-31" in manifest_md
            assert early_cid not in manifest_md

            # Review config enables parallel ~25-point sampling subagents over all mounted sources
            rev = sess["meta"]["review"]
            assert rev["role"] == "semester_review"
            assert "25" in rev["system"]
            assert "spawn_subagent" in rev["system"]
            assert rev["assistant"]["role"] == "semester_assistant"
            assert rev["assistant"]["limit"] >= 1
            assert set(rev["sources"]) >= {
                "sources_manifest.md",
                f"classes/{mid_cid}/raw_log.md",
                f"classes/{late_cid}/note_knowledge.md",
                "materials/lecture8.md",
            }
    finally:
        rt.stop()


def test_extract_material_text_decodes_gb18030() -> None:
    sample = "第一章 基本概念 $a + b = c$"
    assert extract_material_text("notes.tex", sample.encode("gb18030")) == sample


def test_render_check_tool_and_hook(tmp_path) -> None:
    from plugins.semester.render_check import (
        check_markdown_file,
        check_markdown_render_tool,
        require_render_check,
    )

    clean_md = tmp_path / "clean.md"
    clean_md.write_text("# 标题\n\n已知 $a + b = c$．\n", encoding="utf-8")
    broken_md = tmp_path / "broken.md"
    broken_md.write_text("# 标题\n\n自定义命令 $\\mycustomop x$．\n", encoding="utf-8")

    clean_report = check_markdown_file(clean_md, name="note_semester_review.md")
    assert clean_report["ok"] is True
    assert clean_report["error_count"] == 0

    broken_report = check_markdown_file(broken_md, name="note_semester_review.md")
    assert broken_report["ok"] is False
    assert broken_report["error_count"] >= 1
    assert broken_report["issues"][0]["code"] == "katex_error"

    workspace = {"note_semester_review.md": str(broken_md)}
    denied = check_markdown_render_tool(
        {"parameters": {"path": "../secret.md"}, "workspace": workspace}
    )
    assert denied["isError"] is True

    res_broken = check_markdown_render_tool(
        {"parameters": {"path": "note_semester_review.md"}, "workspace": workspace}
    )
    assert res_broken["isError"] is False
    assert res_broken["details"]["error_count"] >= 1

    # Missing tool call blocks completion
    assert (
        require_render_check(
            {
                "review_targets": ["note_semester_review.md"],
                "tool_calls": [],
                "text": '{"correct": true}',
            }
        )
        is not None
    )

    # Error present + correct=true blocks completion
    blocked = require_render_check(
        {
            "review_targets": ["note_semester_review.md"],
            "tool_calls": [
                {"name": "check_markdown_render", "result": res_broken}
            ],
            "text": '{"correct": true, "explanation": "ok", "confidence": 0.9, "findings": []}',
        }
    )
    assert blocked is not None and "continue" in blocked

    # Error present + correct=false is allowed so findings reach writer
    assert (
        require_render_check(
            {
                "review_targets": ["note_semester_review.md"],
                "tool_calls": [
                    {"name": "check_markdown_render", "result": res_broken}
                ],
                "text": '{"correct": false, "explanation": "render err", "confidence": 0.9, "findings": []}',
            }
        )
        is None
    )

    # Clean file + correct=true is allowed
    res_clean = check_markdown_render_tool(
        {
            "parameters": {"path": "note_semester_review.md"},
            "workspace": {"note_semester_review.md": str(clean_md)},
        }
    )
    assert (
        require_render_check(
            {
                "review_targets": ["note_semester_review.md"],
                "tool_calls": [{"name": "check_markdown_render", "result": res_clean}],
                "text": '{"correct": true, "explanation": "ok", "confidence": 0.9, "findings": []}',
            }
        )
        is None
    )


def test_semester_plugin_registers_render_check_extension(tmp_path) -> None:
    from test_agent import CallbackRuntime, StubLLMPlugin

    from config import load_config
    from plugins.agent import AgentPlugin

    sdk = CallbackRuntime()
    semester_plugin = SemesterPlugin()
    rt = build_runtime(
        load_config(data_dir=tmp_path),
        llm=sdk,
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            semester_plugin,
        ],
    )
    rt.start()
    try:
        with user_context("default"):
            agent = rt.services.require("agent")
            writer_sess = agent.create_session(
                "sem-writer-check",
                role="semester_writer",
                meta={
                    "review": {
                        "role": "semester_review",
                        "targets": ["note_semester_review.md"],
                        "sources": [],
                    }
                },
            )
            writer_ext = sdk.sessions[writer_sess.id]["extensions"]
            assert [t["name"] for t in writer_ext["tools"]] == ["check_markdown_render"]
            assert writer_ext["completion_hooks"] == []

            review_ext = writer_ext["reviewer"]
            assert [t["name"] for t in review_ext["tools"]] == ["check_markdown_render"]
            assert any(
                h["owner"] == "semester" and h["id"] == "render_check"
                for h in review_ext["completion_hooks"]
            )

            # Teardown unregisters semester extensions cleanly
            semester_plugin.teardown()
            plain_writer = agent.create_session("plain-writer", role="semester_writer")
            assert sdk.sessions[plain_writer.id]["extensions"]["tools"] == []
    finally:
        rt.stop()


def test_calendar_date_is_structured_and_timezone_free() -> None:
    from datetime import date

    import pytest
    from pydantic import ValidationError

    from api.schemas import CalendarDateIn
    from plugins.semester.plugin import (
        _extract_class_date,
        _normalize_instant_utc,
        _parse_calendar_date,
    )

    # Structured parts and the legacy zero-padded shim both parse to date.
    expected = date(2026, 11, 5)
    assert _parse_calendar_date({"year": 2026, "month": 11, "day": 5}, "开始日期") == expected
    assert _parse_calendar_date("2026-11-05", "开始日期") == expected
    assert _parse_calendar_date(expected, "开始日期") is expected
    assert CalendarDateIn.model_validate("2026-11-05").to_date() == expected
    assert CalendarDateIn.model_validate({"year": 2026, "month": 11, "day": 5}).to_date() == expected

    for invalid in ("2026-1-5", "2026-02-30", "2026-13-01", "2026-11-01T00:00:00Z"):
        with pytest.raises(ValueError):
            _parse_calendar_date(invalid, "开始日期")
    with pytest.raises(ValidationError):
        CalendarDateIn(year=2026, month=2, day=30)
    with pytest.raises(ValidationError):
        CalendarDateIn.model_validate("2026-1-5")

    # Class dates: aware instants take their Shanghai calendar day, naive
    # portal wall-clock times keep their own Y/M/D parts, impossible
    # candidates fall through to the class-id fallback.
    assert _extract_class_date({"class_begin": "2026-11-04T16:30:00Z"}, "x") == date(2026, 11, 5)
    assert _extract_class_date({"class_begin": "2026-11-05 08:00:00"}, "x") == date(2026, 11, 5)
    assert _extract_class_date({"date": {"year": 2026, "month": 9, "day": 15}}, "x") == date(2026, 9, 15)
    assert (
        _extract_class_date({"class_begin": "2026-02-30 08:00:00"}, "course-20261105-0800")
        == date(2026, 11, 5)
    )
    assert _extract_class_date({}, "no-date-here") is None

    # The same instant in different notations dedupes to one UTC form.
    assert _normalize_instant_utc("2026-11-20T10:00:00Z") == _normalize_instant_utc(
        "2026-11-20T18:00:00+08:00"
    )
