import json
import threading
from enum import StrEnum
from html import escape
from pathlib import Path
from core.file_access import publication_lock
from core.navigation import current_navigation
from core.ui import BlockType, Side, StatusLabel
from core.settings_spec import SettingsSpec, SettingType
from integrations.sjtu_canvas import InputError
from .prompts import MODE_LABELS, SUPPLEMENT_LABELS, SupplementLevel
from .types import GenerationState, NoteKind, NoteMode, NotePhase, NotePublication


class OnStopAction(StrEnum):
    DIRECT = "direct"
    FILL = "fill"
    SKIP = "skip"


def note_log_blocks(state, *, message_channel: bool = True):
    agents = [agent for task in state["tasks"] for agent in task["agents"].values()]
    blocks = (
        [
            {
                "type": BlockType.AGENT_ACTIVITY,
                "id": state["session_id"],
                "agents": agents,
                **(
                    {
                        "send_action": "notes.message",
                        "send_values": {"session_id": state["session_id"]},
                    }
                    if message_channel
                    else {"send_action": "", "send_values": {}}
                ),
            }
        ]
        if agents
        else []
    )
    return blocks


class NotesView:
    id = "notes"

    def open_notes(self, session_id, doc=NoteKind.KNOWLEDGE):
        return self._read({"session_id": session_id, "doc": doc})

    def open_logs(self, session_id):
        return self._logs({"session_id": session_id})

    def open_chunk_notes(self, session_id, doc=NoteKind.KNOWLEDGE):
        return self._chunk_read({"session_id": session_id, "doc": doc})

    ON_STOP_LABELS = (
        (OnStopAction.DIRECT, "直接生成笔记"),
        (OnStopAction.FILL, "先补录再生成"),
        (OnStopAction.SKIP, "不自动生成笔记"),
    )

    def __init__(self):
        self.stop_event = threading.Event()
        self.fill_lock = threading.Lock()
        self.notices = {}
        self.fill_threads = {}
        self.gap_filler = None
        self.log_pages = set()

    def setup(self, ctx, pipeline):
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.pipeline = pipeline
        self.settings.register(
            SettingsSpec(
                key="notes.on_stop",
                default=OnStopAction.DIRECT,
                type=SettingType.SELECT,
                label="课次结束策略",
                options=list(self.ON_STOP_LABELS),
                group="笔记",
                section="课次结束策略",
                description="未能开始补录时，使用已有来源生成笔记．",
                order=100,
            ),
            plugin_id=self.id,
        )
        if not ctx.ui.has_tab("note"):
            ctx.ui.add_tab(Side.RIGHT, "note", "笔记", order=20, plugin_id=self.id)
        ctx.ui.add_toolbox_item(
            "note",
            "notes.final",
            "",
            order=10,
            render=self._render,
            plugin_id=self.id,
        )
        ctx.ui.add_toolbox_item(
            "note",
            "notes.chunks",
            "",
            order=11,
            render=self._render_chunks,
            plugin_id=self.id,
        )
        for action, handler in (
            ("read", self._read),
            ("logs", self._logs),
            ("set_mode", self._set_mode),
            ("set_generation_mode", self._set_generation_mode),
            ("set_supplement_level", self._set_supplement_level),
            ("fill_again", self._fill_again),
            ("delete", self._delete),
            ("generate", self._generate),
            ("update", self._update),
            ("stop", self._stop),
            ("chunk_toggle", self._chunk_toggle),
            ("chunk_read", self._chunk_read),
        ):
            ctx.ui.register_action(f"notes.{action}", handler, plugin_id=self.id)
        ctx.events.on("session.stopped", self._stopped, plugin_id=self.id)

    def _render(self):
        sid = current_navigation().class_id
        if not sid or sid == "boot":
            return []
        status = self.pipeline.status(sid)
        state = status["generation_state"]
        state_label = {
            GenerationState.NOT_STARTED: StatusLabel.NOT_STARTED,
            GenerationState.GENERATING: StatusLabel.RUNNING,
            GenerationState.FINISHED: StatusLabel.FINISHED,
        }[state]
        actions = {
            GenerationState.NOT_STARTED: [("generate", "生成笔记", "primary")],
            GenerationState.GENERATING: [("stop", "停止生成", "secondary")],
            GenerationState.FINISHED: [("delete", "删除笔记", "danger")],
        }[state]
        if state == GenerationState.FINISHED:
            phase = status["phase"]
            if phase == NotePhase.CANCELLED:
                state_label = StatusLabel.CANCELLED
            elif phase == NotePhase.FAILED or (
                phase != NotePhase.PUBLISHED and status["failed_chunks"]
            ):
                state_label = StatusLabel.FAILED
            if status.get("can_update"):
                actions.insert(0, ("update", "更新完整笔记", "primary"))
            elif not status.get("has_publication"):
                if state_label in (StatusLabel.CANCELLED, StatusLabel.FAILED):
                    actions.insert(0, ("generate", "补充笔记", "primary"))
                elif phase != NotePhase.PUBLISHED:
                    actions.insert(0, ("generate", "生成笔记", "primary"))
        state_theme = {
            StatusLabel.NOT_STARTED: "secondary",
            StatusLabel.RUNNING: "primary",
            StatusLabel.FINISHED: "success",
            StatusLabel.CANCELLED: "secondary",
            StatusLabel.FAILED: "danger",
        }[state_label]
        generation_buttons = "".join(
            f'<button type="button" class="btn-solid theme-{theme}" data-action="notes.{action}">{label}</button>'
            for action, label, theme in actions
        )

        def options(labels, selected):
            return "".join(
                f'<option value="{key}"{" selected" if key == selected else ""}>{text}</option>'
                for key, text in labels
            )

        mode = OnStopAction(self.settings.get("notes.on_stop", OnStopAction.DIRECT))
        generation_mode = str(
            self.settings.get("notes.generation_mode", NoteMode.DEFAULT)
        )
        supplement_level = str(
            self.settings.get("notes.supplement_level", SupplementLevel.NONE)
        )
        generation_options = options(
            MODE_LABELS.items(),
            generation_mode if generation_mode in MODE_LABELS else NoteMode.DEFAULT,
        )
        supplement_options = options(
            SUPPLEMENT_LABELS.items(),
            supplement_level
            if supplement_level in SUPPLEMENT_LABELS
            else SupplementLevel.NONE,
        )
        stop_options = options(self.ON_STOP_LABELS, mode)
        notice = self.notices.get(sid)
        notice_html = (
            f'<p class="fg-2 mt-2 mb-0" role="status">{escape(notice)}</p>'
            if notice
            else ""
        )
        return [
            {
                "type": BlockType.HTML,
                "html": f"""<section class="sidebar-section" aria-label="完整笔记">
              <div class="d-flex align-items-center justify-content-between gap-2 mb-3">
                <h3 class="fs-md fw-semibold mb-0">完整笔记</h3>
                <span class="badge theme-{state_theme}" role="status">{state_label}</span>
              </div>
              {notice_html}
              <div class="d-flex flex-wrap align-items-center gap-2{" mt-2" if notice else ""}">
                <button type="button" class="btn-outline theme-primary" data-action="notes.read">打开完整笔记</button>
                <button type="button" class="btn-outline theme-secondary" data-action="notes.logs">查看日志</button>
                {generation_buttons}
              </div>
              <div class="mt-3 pt-3 border-top">
                <label class="d-block fw-semibold mb-2" for="notes-generation-mode">笔记生成模式</label>
                <select id="notes-generation-mode" name="generation_mode" class="form-control min-w-0"
                  data-change-action="notes.set_generation_mode">{generation_options}</select>
              </div>
              <div class="mt-3 pt-3 border-top">
                <label class="d-block fw-semibold mb-2" for="notes-supplement-level">课外补充范围</label>
                <select id="notes-supplement-level" name="supplement_level" class="form-control min-w-0"
                  data-change-action="notes.set_supplement_level">{supplement_options}</select>
              </div>
              <div class="mt-3 pt-3 border-top">
                <label class="d-block fw-semibold mb-2" for="notes-on-stop">课次结束策略</label>
                <select id="notes-on-stop" name="mode" class="form-control min-w-0"
                  data-change-action="notes.set_mode">{stop_options}</select>
              </div>
            </section>""",
            }
        ]

    def _action_sid(self, payload):
        sid = str(payload.get("session_id", current_navigation().class_id) or "")
        return (
            sid if sid not in ("", ".", "..", "boot") and Path(sid).name == sid else ""
        )

    def _delete(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        deleted = self.pipeline.delete(sid)
        if not deleted:
            return {"ok": False, "refresh": True, "message": "仅已结束的笔记可删除"}
        return {"ok": True, "refresh": True, "message": "已删除笔记"}

    def _generate(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        started = self.pipeline.start(sid)
        if not started:
            return {
                "ok": False,
                "refresh": True,
                "message": "笔记未开始生成，请检查状态和来源",
            }
        return {"ok": True, "refresh": True, "message": "正在生成笔记"}

    def _update(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        if not self.pipeline.update(sid):
            return {
                "ok": False,
                "refresh": True,
                "message": "完整笔记未开始更新．请检查课次状态和来源．",
            }
        return {"ok": True, "refresh": True, "message": "正在更新完整笔记．"}

    def _stop(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        stopped = self.pipeline.stop(sid)
        if not stopped:
            return {"ok": False, "refresh": True, "message": "仅正在生成的笔记可停止"}
        return {"ok": True, "refresh": True, "message": "已停止生成笔记"}

    def _read(self, payload):
        return self._open_document(payload, NotePublication.FINAL)

    def _page_title(self, sid, prefix):
        nav = current_navigation()
        meta = (nav.class_meta if nav.class_id == sid else {}) or self._meta(sid)
        course = str(
            meta.get("course_name") or meta.get("name") or meta.get("title") or ""
        ).strip()
        label = str(meta.get("class_label") or meta.get("label") or "").strip()
        suffix = " ".join(part for part in (course, label) if part)
        return f"{prefix} · {suffix}" if suffix else prefix

    def _note_documents(self, sid, publication):
        root = self.ctx.data_dir / "sessions" / sid / "notes"
        docs = []
        with publication_lock(root):
            for key, (name, label) in self.pipeline.note_files(publication).items():
                path = root / name
                if path.is_file():
                    docs.append({"key": key, "label": label, "path": str(path)})
        return docs

    @staticmethod
    def _note_page_key(sid, publication):
        return (
            f"{sid}:notes"
            if publication is NotePublication.FINAL
            else f"{sid}:chunk-notes"
        )

    def toc_documents(self, sid):
        sid = self._action_sid({"session_id": sid})
        if not sid:
            return "", []
        for publication in (NotePublication.FINAL, NotePublication.CHUNK):
            if docs := self._note_documents(sid, publication):
                return self._note_page_key(sid, publication), docs
        return "", []

    def _open_document(self, payload, publication):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        docs = self._note_documents(sid, publication)
        title = "完整笔记" if publication is NotePublication.FINAL else "分段笔记"
        if not docs:
            return {"ok": False, "message": f"还没有可读的{title}．生成后再打开．"}
        page = self.ctx.require("reader").show(
            title=self._page_title(sid, title),
            docs=docs,
            active=str(
                payload.get("doc") or current_navigation().doc or NoteKind.KNOWLEDGE
            ),
            page_key=self._note_page_key(sid, publication),
            owner=self.id,
        )
        return {"ok": True, "open_page": page}

    def _logs(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        page = f"notes:logs:{sid}"
        title = self._page_title(sid, "Agent 日志")
        if not self.ctx.ui.has_page(page):
            self.ctx.ui.add_page(
                page,
                title,
                render=lambda sid=sid: self._render_logs(sid),
                order=6,
                plugin_id=self.id,
            )
        else:
            self.ctx.ui.set_page_title(page, title)
        self.log_pages.add(page)
        self.ctx.ui.open_page(page)
        return {"ok": True, "open_page": page}

    def _render_logs(self, sid):
        blocks = note_log_blocks(
            self.pipeline.status(sid),
            message_channel=self.ctx.ui.has_action("notes.message"),
        )
        return blocks or [
            {
                "type": BlockType.TEXT,
                "text": "无 Agent 日志．",
            }
        ]

    def _set_generation_mode(self, payload):
        try:
            mode = NoteMode(payload.get("generation_mode"))
        except ValueError:
            return {"ok": False, "message": "笔记生成模式无效．请重新选择．"}
        self.settings.set("notes.generation_mode", mode)
        return {"ok": True, "refresh": True}

    def _set_supplement_level(self, payload):
        try:
            level = SupplementLevel(payload.get("supplement_level"))
        except ValueError:
            return {"ok": False, "message": "课外补充范围无效．"}
        self.settings.set("notes.supplement_level", level)
        return {"ok": True, "refresh": True}

    def _set_mode(self, payload):
        try:
            mode = OnStopAction(payload.get("mode"))
        except ValueError:
            return {"ok": False, "message": "未知的课后处理方式"}
        self.settings.set("notes.on_stop", mode)
        return {"ok": True, "refresh": True}

    def _meta(self, sid):
        session = self.ctx.streams.get_session(sid)
        if session is not None:
            return session.meta
        path = self.ctx.data_dir / "sessions" / sid / "meta.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        meta = raw.get("meta", raw)
        return meta if isinstance(meta, dict) else {}

    def _stopped(self, event):
        sid = str(event.get("session_id", ""))
        if not sid or sid == "boot":
            return
        meta = event.get("meta")
        if meta is None:
            meta = self._meta(sid)
        session = self.ctx.streams.get_session(sid)
        if (
            event.get("started_at") is not None
            and session is not None
            and session.started_at != event.get("started_at")
        ):
            return
        if meta.get("input_failed") or meta.get("processing_cancelled"):
            return
        if meta.get("fill_for"):
            self.pipeline.finalize(str(meta["fill_for"]))
            return
        mode = OnStopAction(self.settings.get("notes.on_stop", OnStopAction.DIRECT))
        if mode == OnStopAction.DIRECT:
            self.pipeline.finalize(sid)
        elif mode == OnStopAction.FILL:
            self._request_fill(sid)

    def _fill_again(self, payload):
        sid = self._action_sid(payload)
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        if not self._request_fill(sid):
            return {"ok": False, "message": "该课次已在查询录播．"}
        return {"ok": True, "message": "正在查询录播．", "refresh": True}

    def _request_fill(self, sid):
        with self.fill_lock:
            if self.stop_event.is_set() or sid in self.fill_threads:
                return False
            self.notices[sid] = "正在查询录播．"
            thread = threading.Thread(
                target=self._fill, args=(sid,), name=f"notes-fill-{sid}", daemon=True
            )
            self.fill_threads[sid] = thread
            thread.start()
        self.ctx.ui.refresh("notes.fill")
        return True

    def _fill(self, sid):
        try:
            self._query_recording(sid)
        finally:
            with self.fill_lock:
                del self.fill_threads[sid]
            self.ctx.ui.refresh("notes.fill")

    def _query_recording(self, sid):
        if self.stop_event.is_set():
            return
        gap_filler = self.gap_filler
        try:
            if gap_filler and gap_filler(sid):
                self.notices.pop(sid, None)
                return
        except InputError as exc:
            reason = str(exc)
        except Exception:
            self.ctx.logger.exception("Recording query failed for %s", sid)
            reason = "录播查询失败．"
        else:
            reason = "未取得录播．" if gap_filler else "补录不可用．"
        if not self.stop_event.is_set():
            if self.pipeline.finalize(sid):
                reason += "笔记将使用已有来源．"
            self.notices[sid] = reason

    def teardown(self):
        with self.fill_lock:
            self.stop_event.set()
            threads = tuple(self.fill_threads.values())
        for thread in threads:
            thread.join()
        for action in (
            "read",
            "logs",
            "set_mode",
            "set_generation_mode",
            "set_supplement_level",
            "fill_again",
            "delete",
            "generate",
            "update",
            "stop",
            "chunk_toggle",
            "chunk_read",
        ):
            self.ctx.ui.unregister_action(f"notes.{action}")
        self.ctx.ui.remove_toolbox_item("notes.final")
        self.ctx.ui.remove_toolbox_item("notes.chunks")
        for page in self.log_pages:
            self.ctx.ui.remove_page(page)

    def _render_chunks(self):
        sid = current_navigation().class_id
        if not sid or sid == "boot":
            return []
        status = self.pipeline.status(sid)
        enabled = bool(self.settings.get("notes.chunks_enabled", True))
        errors = len(status["errors"])
        gaps = f"，缺口 {errors} 项" if errors else ""
        return [
            {
                "type": BlockType.HTML,
                "html": f'''<section class="sidebar-section" aria-label="分段笔记">
              <div class="d-flex align-items-center justify-content-between gap-2 mb-2">
                <h3 class="fs-md fw-semibold mb-0">分段笔记</h3>
                <div class="d-flex align-items-center gap-2">
                  <div class="switch">
                    <input id="chunk-notes-enabled" type="checkbox" role="switch" switch
                      data-change-action="notes.chunk_toggle"{" checked" if enabled else ""}>
                  </div>
                </div>
              </div>
              <p class="fg-2 mb-3" role="status">已发布至 {status["published_end"]:.0f} 秒{gaps}</p>
              <button type="button" class="btn-outline theme-primary" data-action="notes.chunk_read">打开分段笔记</button>
            </section>''',
            }
        ]

    def _chunk_toggle(self, payload):
        enabled = payload.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.lower() in ("true", "1", "yes", "on")
        self.settings.set("notes.chunks_enabled", bool(enabled))
        self.ctx.ui.refresh("notes.toggle")
        return {"ok": True, "refresh": True}

    def _chunk_read(self, payload):
        return self._open_document(payload, NotePublication.CHUNK)
