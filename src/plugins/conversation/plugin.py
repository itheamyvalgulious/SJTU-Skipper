"""Store conversation history and route messages to the active provider."""

from __future__ import annotations

import html
import json
import logging
import shutil
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from core.plugin import Plugin, PluginContext
from core.ui import BlockType, Side, render_markdown

LOG = logging.getLogger("lecture_agent.plugin.conversation")
LIST_TAB = "conversations"
PAGE_PREFIX = "conversation:"

BUSY_MESSAGE = "对话正在处理请求．请等待处理完成后重试．"


def _values(payload):
    nested = payload.get("values")
    return nested if isinstance(nested, Mapping) else payload


class Conversation:
    def __init__(self, conversation_id, kind, title, context, path, *, transient=False):
        self.id = conversation_id
        self.kind = kind
        self.title = title
        self.context = dict(context)
        self.path = Path(path)
        self.transient = bool(transient)

    @property
    def directory(self) -> Path:
        return self.path.parent

    def messages(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        try:
            lines = self.path.read_text("utf-8", errors="replace").splitlines()
        except OSError:
            return rows
        for line in lines:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows


ConversationWork = Callable[[Conversation], None]
SendHandler = Callable[[Conversation, str], None]
ControlsHandler = Callable[[Conversation, list[dict[str, Any]]], list[dict[str, Any]]]
InterruptHandler = Callable[[Conversation, str], bool]


@dataclass(frozen=True)
class _Provider:
    send: SendHandler
    controls: ControlsHandler | None
    interrupt: InterruptHandler | None


class ConversationPlugin(Plugin):
    id = "conversation"
    requires = ("settings", "reader")
    optional_requires = ("input",)
    provides = ("conversation",)
    action_namespace = "conversation"

    def __init__(self) -> None:
        self._conversations: _Conversations | None = None

    def setup(self, ctx: PluginContext) -> None:
        self._conversations = _Conversations(ctx)
        ctx.register_service("conversation", self._conversations)
        self._conversations._register_ui()

    def teardown(self) -> None:
        if self._conversations is not None:
            self._conversations._close()
            self._conversations = None


class _Conversations:
    def __init__(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._items: dict[str, Conversation] = {}
        self._providers: dict[str, _Provider] = {}
        self._operations: dict[str, deque[str]] = {}
        self._draining: set[str] = set()
        self._pool: ThreadPoolExecutor | None = ThreadPoolExecutor(
            thread_name_prefix="conversation"
        )
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)

    def _register_ui(self) -> None:
        ctx = self.ctx
        for action, handler in (
            ("conversation.send", self._send),
            ("conversation.open", self._open_action),
            ("conversation.delete", self._delete_action),
        ):
            ctx.ui.register_action(action, handler, plugin_id=ctx.plugin_id)
        ctx.ui.add_tab(Side.LEFT, LIST_TAB, "对话", order=10, plugin_id=ctx.plugin_id)
        ctx.ui.add_toolbox_item(
            LIST_TAB,
            "conversation.list",
            "",
            render=self._render_list,
            order=0,
            plugin_id=ctx.plugin_id,
        )
        input_service = ctx.service("input")
        if input_service is not None:
            input_service.register_class_children(ctx.plugin_id, self._tree_children)
        self._load_existing()

    def _close(self) -> None:
        ctx = self.ctx
        with self._lock:
            pool = self._pool
            self._pool = None
            self._providers.clear()
        if pool is not None:
            pool.shutdown(wait=True)
        input_service = ctx.service("input")
        if input_service is not None:
            input_service.unregister_class_children(ctx.plugin_id)
        with self._lock:
            self._items.clear()

    # -- providers -----------------------------------------------------
    def register_provider(
        self,
        kind: str,
        send: SendHandler,
        controls: ControlsHandler | None = None,
        *,
        interrupt: InterruptHandler | None = None,
    ) -> None:
        with self._lock:
            if self._pool is None or kind in self._draining:
                raise RuntimeError(f"Cannot register conversation provider: {kind}")
            if kind in self._providers:
                raise ValueError(f"Conversation provider is already registered: {kind}")
            self._providers[kind] = _Provider(send, controls, interrupt)
        self.ctx.ui.refresh("conversation.provider")

    def unregister_provider(self, kind: str) -> None:
        with self._idle:
            self._providers.pop(kind, None)
            self._draining.add(kind)
            self._idle.wait_for(
                lambda: (
                    not any(self._items[cid].kind == kind for cid in self._operations)
                )
            )
            self._draining.discard(kind)
        self.ctx.ui.refresh("conversation.provider")

    def is_busy(self, conversation_id: str) -> bool:
        with self._lock:
            return str(conversation_id) in self._operations

    def submit(self, conversation_id: str, work: ConversationWork) -> dict[str, Any]:
        with self._lock:
            return self._submit_locked(conversation_id, work, "")

    def _submit_locked(
        self, conversation_id: str, work: ConversationWork, message: str
    ) -> dict[str, Any]:
        conversation = self._items.get(conversation_id)
        provider = self._providers.get(conversation.kind) if conversation else None
        pool = self._pool
        if provider is None or pool is None:
            return {"ok": False, "message": "对话不可用．请重新打开对话．"}
        if conversation_id in self._operations:
            return {"ok": False, "message": BUSY_MESSAGE}
        pending: deque[str] = deque()
        self._operations[conversation_id] = pending
        try:
            if message:
                self._write_message(conversation, "user", message)
            pool.submit(self._run_operation, conversation, provider, work, pending)
        except BaseException:
            del self._operations[conversation_id]
            raise
        self.ctx.ui.refresh("conversation.start")
        return {"ok": True, "refresh": True}

    def _run_operation(
        self,
        conversation: Conversation,
        provider: _Provider,
        work: ConversationWork,
        pending: deque[str],
    ) -> None:
        conversation_id = conversation.id
        text = None
        try:
            while True:
                try:
                    if text is None:
                        work(conversation)
                    else:
                        provider.send(conversation, text)
                except Exception as exc:
                    self._record_failure(conversation, exc)
                with self._lock:
                    while pending:
                        text = pending.popleft()
                        try:
                            self._write_message(conversation, "user", text)
                        except OSError as exc:
                            self._record_failure(conversation, exc)
                        else:
                            break
                    else:
                        del self._operations[conversation_id]
                        self._idle.notify_all()
                        return
                self.ctx.ui.refresh("conversation.start")
        except BaseException:
            with self._lock:
                del self._operations[conversation_id]
                self._idle.notify_all()
            raise
        finally:
            self.ctx.ui.refresh("conversation.finish")

    def _record_failure(self, conversation: Conversation, exc: Exception) -> None:
        LOG.exception("Conversation operation failed: %s", conversation.id)
        try:
            self.append(conversation.id, "system", f"处理失败：{exc}")
        except OSError:
            LOG.exception("Cannot save conversation error: %s", conversation.id)

    def interrupt_pending(self, conversation_id: str) -> None:
        with self._lock:
            conversation = self._items.get(str(conversation_id))
            if conversation is not None:
                self._interrupt_pending_locked(conversation)

    def _interrupt_pending_locked(self, conversation: Conversation) -> None:
        provider = self._providers.get(conversation.kind)
        pending = self._operations.get(conversation.id)
        if provider is None or provider.interrupt is None or not pending:
            return
        while pending:
            text = pending[0]
            try:
                accepted = provider.interrupt(conversation, text)
            except Exception:
                LOG.exception("Conversation interrupt failed: %s", conversation.id)
                return
            if not accepted:
                return
            pending.popleft()
            try:
                self._write_message(conversation, "user", text)
            except OSError as exc:
                self._record_failure(conversation, exc)
            self.ctx.ui.refresh("conversation.interrupt")

    # -- persistence ---------------------------------------------------
    def _root(self) -> Path:
        return self.ctx.data_dir / "conversations"

    def _load_existing(self) -> None:
        root = self._root()
        if not root.is_dir():
            return
        for directory in sorted(root.iterdir()):
            if not directory.is_dir():
                continue
            meta_path = directory / "meta.json"
            try:
                meta = json.loads(meta_path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                LOG.warning("ignoring unreadable conversation metadata: %s", meta_path)
                continue
            conversation_id = str(meta.get("id") or directory.name)
            if not conversation_id or conversation_id != directory.name:
                LOG.warning("ignoring conversation with mismatched id: %s", directory)
                continue
            kind = str(meta.get("kind") or "")
            if not kind:
                continue
            conversation = Conversation(
                conversation_id,
                kind,
                str(meta.get("title") or conversation_id),
                meta.get("context") or {},
                directory / "messages.jsonl",
                transient=bool(meta.get("transient")),
            )
            with self._lock:
                self._items[conversation_id] = conversation
            self._add_page(conversation)

    def _add_page(self, conversation: Conversation) -> None:
        self.ctx.ui.add_page(
            PAGE_PREFIX + conversation.id,
            conversation.title,
            render=lambda: self._render(conversation.id),
            order=9,
            plugin_id=self.ctx.plugin_id,
        )

    def create(self, kind, title, context, *, transient=False) -> str:
        conversation_id = uuid.uuid4().hex[:12]
        directory = self._root() / conversation_id
        directory.mkdir(parents=True, exist_ok=True)
        conversation = Conversation(
            conversation_id,
            str(kind),
            str(title),
            context,
            directory / "messages.jsonl",
            transient=transient,
        )
        (directory / "meta.json").write_text(
            json.dumps(
                {
                    "id": conversation_id,
                    "kind": conversation.kind,
                    "title": conversation.title,
                    "context": conversation.context,
                    "transient": conversation.transient,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            "utf-8",
        )
        with self._lock:
            self._items[conversation_id] = conversation
        self._add_page(conversation)
        self.ctx.ui.open_page(PAGE_PREFIX + conversation_id)
        self.ctx.ui.refresh("conversation.create")
        return conversation_id

    def delete(self, conversation_id) -> bool:
        with self._lock:
            conversation = self._items.get(str(conversation_id))
            if conversation is None or conversation.id in self._operations:
                return False
            shutil.rmtree(conversation.directory)
            del self._items[conversation.id]
            page = PAGE_PREFIX + conversation.id
        self.ctx.ui.remove_page(page)
        self.ctx.ui.refresh("conversation.delete")
        return True

    def get(self, conversation_id):
        with self._lock:
            return self._items.get(str(conversation_id))

    def user_messages(self, conversation_id: str) -> tuple[str, ...]:
        with self._lock:
            conversation = self._items[conversation_id]
            return tuple(
                row["text"] for row in conversation.messages() if row["role"] == "user"
            )

    def append(self, conversation_id, role, text, *, data=None) -> None:
        with self._lock:
            conversation = self._items.get(str(conversation_id))
            if conversation is None:
                return
            self._write_message(conversation, role, text, data=data)
        self.ctx.ui.refresh("conversation")

    @staticmethod
    def _write_message(
        conversation: Conversation, role: str, text: str, *, data=None
    ) -> None:
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "role": str(role),
            "text": str(text),
        }
        if data:
            entry["data"] = data
        with conversation.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def for_class(self, class_id):
        with self._lock:
            items = [item for item in self._items.values() if not item.transient]
        rows = []
        for item in items:
            if str(item.context.get("session_id") or "") != str(class_id):
                continue
            kind = "教学对话" if item.kind == "teaching" else "提问"
            rows.append(
                {"id": item.id, "label": kind, "title": item.title, "kind": item.kind}
            )
        rows.sort(key=lambda row: row["title"])
        return rows

    def _tree_children(self, class_id: str):
        return [
            {
                "id": f"conversation:{row['id']}",
                "label": row["label"],
                "subtitle": row["title"],
                "action": {"action": "conversation.open", "value": {"id": row["id"]}},
            }
            for row in self.for_class(class_id)
        ]

    # -- actions -------------------------------------------------------
    def _send(self, payload):
        values = _values(payload)
        conversation_id = str(values.get("conversation_id") or "")
        text = str(values.get("message") or "").strip()
        if not text:
            return {"ok": False, "message": "请输入消息．"}
        with self._lock:
            conversation = self._items.get(conversation_id)
            provider = self._providers.get(conversation.kind) if conversation else None
            if provider is None:
                return {"ok": False, "message": "对话不可用．请重新打开对话．"}
            pending = self._operations.get(conversation_id)
            if pending is not None:
                if provider.interrupt is None:
                    return {"ok": False, "message": BUSY_MESSAGE}
                pending.append(text)
                self._interrupt_pending_locked(conversation)
                return {"ok": True, "refresh": True}
            return self._submit_locked(
                conversation_id, lambda item: provider.send(item, text), text
            )

    def _delete_action(self, payload):
        conversation_id = str(_values(payload).get("id") or "")
        if not self.delete(conversation_id):
            if self.is_busy(conversation_id):
                return {"ok": False, "message": BUSY_MESSAGE}
            return {"ok": False, "message": "对话已不存在．"}
        return {"ok": True, "refresh": True, "message": "已删除对话"}

    def _open_action(self, payload):
        conversation_id = str(_values(payload).get("id") or "")
        if self.get(conversation_id) is None:
            return {"ok": False, "message": "对话已不存在．"}
        return {"ok": True, "open_page": PAGE_PREFIX + conversation_id}

    # -- UI ------------------------------------------------------------
    def _render_list(self):
        with self._lock:
            items = [item for item in self._items.values() if not item.transient]
            busy = set(self._operations)
        groups: dict[str, dict[str, list[Conversation]]] = {}
        for item in items:
            course = str(item.context.get("course") or "未归属课程")
            session = str(
                item.context.get("session_title")
                or item.context.get("session_id")
                or "未分组"
            )
            groups.setdefault(course, {}).setdefault(session, []).append(item)
        blocks: list[dict[str, Any]] = []
        if not groups:
            blocks.append({"type": BlockType.TEXT, "text": "还没有对话。"})
            return blocks
        for course, sessions in groups.items():
            blocks.append(
                {
                    "type": BlockType.HTML,
                    "html": f'<div class="conv-side-course">{html.escape(course)}</div>',
                }
            )
            for session, conversations in sessions.items():
                blocks.append(
                    {
                        "type": BlockType.HTML,
                        "html": f'<div class="conv-side-session">{html.escape(session)}</div>',
                    }
                )
                rows = []
                for item in conversations:
                    payload = html.escape(
                        json.dumps({"id": item.id}, ensure_ascii=False), quote=True
                    )
                    disabled = " disabled" if item.id in busy else ""
                    rows.append(
                        '<div class="conv-list-row">'
                        f'<button type="button" class="conv-list-item" data-action="conversation.open" data-value="{payload}">'
                        f'<span class="conv-list-title">{html.escape(item.title)}</span>'
                        f'<span class="conv-list-kind">{html.escape("教学" if item.kind == "teaching" else "提问")}</span>'
                        "</button>"
                        f'<button type="button" class="conv-list-delete" data-action="conversation.delete" data-value="{payload}" title="删除对话"{disabled}>×</button>'
                        "</div>"
                    )
                blocks.append(
                    {
                        "type": BlockType.HTML,
                        "html": '<div class="conv-list">' + "".join(rows) + "</div>",
                    }
                )
        return blocks

    def _render(self, conversation_id: str):
        with self._lock:
            conversation = self._items.get(conversation_id)
            if conversation is None:
                return [{"type": BlockType.TEXT, "text": "对话已不存在．"}]
            provider = self._providers.get(conversation.kind)
            pending = self._operations.get(conversation_id)
            busy = pending is not None
            queued = len(pending) if pending is not None else 0
            entries = conversation.messages()
        blocks = [{"type": BlockType.MARKDOWN, "text": f"### {conversation.title}"}]
        bubbles = []
        for entry in entries:
            if "text" not in entry:
                continue
            role = str(entry.get("role") or "")
            label = {"user": "你", "assistant": "助教", "system": "系统"}.get(
                role, role
            )
            bubbles.append(
                f'<div class="conv-row conv-{html.escape(role)}">'
                f'<div class="conv-role">{html.escape(label)}</div>'
                f'<div class="conv-bubble">{render_markdown(str(entry.get("text", "")))}</div>'
                f"</div>"
            )
        blocks.append(
            {
                "type": BlockType.HTML,
                "id": "conversation.messages",
                "html": f'<div class="markdown prose conv-messages" data-kind="{html.escape(conversation.kind, quote=True)}">'
                + "".join(bubbles)
                + "</div>",
            }
        )
        if provider is not None and provider.controls is not None:
            blocks.extend(provider.controls(conversation, entries))
        status = ""
        if queued:
            status = f"正在处理请求（{queued} 条消息等待处理）"
        elif busy:
            status = "正在处理请求"
        elif provider is None:
            status = "对话暂不可用"
        blocks.append(
            {
                "type": BlockType.HTML,
                "id": "conversation.composer",
                "composer_status": status,
                "composer_disabled": provider is None
                or (busy and provider.interrupt is None),
                "html": (
                    '<form class="conv-composer" data-action="conversation.send">'
                    f'<input type="hidden" name="conversation_id" value="{html.escape(conversation_id, quote=True)}">'
                    '<div class="conv-status" role="status"></div>'
                    '<div class="conv-composer-row">'
                    '<textarea name="message" rows="1" placeholder="输入消息" aria-label="消息" required></textarea>'
                    '<button type="submit" class="conv-send">发送</button>'
                    "</div></form>"
                ),
            }
        )
        return blocks
