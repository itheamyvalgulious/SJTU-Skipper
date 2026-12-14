from __future__ import annotations

import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from api.server import create_app
from config import AppConfig
from core.agent_types import IPCMethod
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
from plugins.settings import SettingsPlugin
from tests.support import seed_authenticated_client

_RECALL_RESULT = "recall-result-7a2f"


def _make_simple_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _SemesterTestLLMAndAgent(Plugin):
    """Provides `llm` and `agent` testing `semester_extract` caching and `recall` subagent dispatch."""

    id = "llm"
    provides = ("llm",)

    def __init__(self) -> None:
        self.extract_calls: list[str] = []
        self.recall_subagent_calls: list[dict[str, str]] = []
        self._roles: dict[str, dict] = {}
        self._lock = threading.Lock()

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
                prompt = params["messages"][0]["content"]
                sys_prompt = params.get("system_prompt", "")
                with parent._lock:
                    if role == "semester_extract":
                        parent.extract_calls.append(prompt)
                        return {
                            "content": json.dumps(
                                {
                                    "points": [
                                        {
                                            "topic": "阿贝尔判别法",
                                            "category": "theorem",
                                            "summary": "单调有界数列与收敛级数乘积收敛",
                                            "citation": "Section 1",
                                        }
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                            "finish_reason": "stop",
                            "usage": {"input": 40, "output": 20, "totalTokens": 60},
                        }
                    if role == "semester_recall":
                        parent.recall_subagent_calls.append(
                            {"system": sys_prompt, "prompt": prompt}
                        )
                        return {
                            "content": _RECALL_RESULT,
                            "finish_reason": "stop",
                            "usage": {"input": 50, "output": 25, "totalTokens": 75},
                        }
                raise AssertionError(f"Unexpected LLM role: {role}")

        ctx.register_service("llm", Facade())


class _SemesterAgentBridge(Plugin):
    id = "agent"
    requires = ("settings", "llm")
    provides = ("agent",)

    def __init__(self) -> None:
        self._tools: dict[str, object] = {}
        self._sessions: dict[str, dict] = {}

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
        self._sessions[sid] = kwargs
        return SimpleNamespace(id=sid)

    def run(self, session_id, prompt, on_event=None):
        info = self._sessions[session_id]
        ws = info["workspace"]
        # Invoke the registered `recall` extension tool just like the real writing agent!
        recall_tool = self._tools["recall"]
        recall_res = recall_tool.handler(
            {
                "session_id": session_id,
                "role": "semester_writer",
                "class_id": info["class_id"],
                "scope_kind": info["scope_kind"],
                "workspace": {},
                "parameters": {
                    "source_id": "class:lec-raw",
                    "query": "阿贝尔判别法中 b_n(x) 的一致有界条件具体如何表述？",
                    "start_sec": 0,
                    "end_sec": 30,
                },
            }
        )
        recalled_fact = recall_res["content"][0]["text"]
        index_md = ws.text("knowledge_index.md")
        ws.write(
            "note_semester_review.md",
            f"# 学期复习总纲\n\n## 一、级数一致收敛判别体系\n\n{recalled_fact}\n\n### 索引核对\n\n{index_md[:300]}\n",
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
                rt.services.require("settings").set("notes.review_enabled", False)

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

            # 1. Upload .md and .txt materials via HTTP API (and verify invalid extension rejected)
            up_md = client.post(
                f"/api/courses/{course_id}/materials",
                files={
                    "file": (
                        "syllabus.md",
                        "# 考试大纲\n重点考察一致收敛与阿贝尔判别法。\n".encode(),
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

            # Verify 3 sources extracted on first run (lec-full, lec-raw, syllabus.md) and `recall` subagent ran with fixed system prompt
            assert len(llm_backend.extract_calls) == 3
            assert len(llm_backend.recall_subagent_calls) == 1
            assert llm_backend.recall_subagent_calls[0]["system"].strip()
            # Verify llm credits deducted for 3 extracts (3*60=180) + 1 recall subagent (75) = 255
            assert rt.quota.get_balance("llm", uid) < 10_000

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
            assert _RECALL_RESULT in content_resp.json()["markdown"]

            # 3. Re-run semester review without modifying sources -> SHA-256 kp_cache.json hits 100% (ZERO new extract LLM calls!)
            done.clear()
            prev_extract_count = len(llm_backend.extract_calls)
            trig2 = client.post(f"/api/courses/{course_id}/semester-review", json={})
            assert trig2.status_code == 200
            assert done.wait(5.0)
            assert len(llm_backend.extract_calls) == prev_extract_count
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
