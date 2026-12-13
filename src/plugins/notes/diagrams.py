from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.file_access import publication_lock
from core.scheduler import StepContext

from .tikz import preview_png, render_graph


class Diagrams:
    def __init__(self, ctx: StepContext, notify: Callable[[], None]):
        self.root = ctx.workspace.path("tikz-graphs")
        self.root.mkdir(exist_ok=True)
        ctx.workspace.replace_directory_on_commit("tikz-graphs")
        self.cancelled = ctx.is_cancelled
        self.notify = notify
        self.lock = publication_lock(self.root)
        self.closed = False
        self.rendered: dict[Path, bytes] = {}
        self.pending: dict[Path, tuple[bytes, bytes]] = {}
        for path in self.root.iterdir():
            if path.is_symlink() or (path.is_file() and path.suffix != ".tex"):
                path.unlink()

    def close(self):
        with self.lock:
            self.closed = True
            self.pending.clear()

    def stopped(self) -> bool:
        return self.closed or self.cancelled()

    def _save(self, path: Path, source: bytes, svg: bytes):
        with NamedTemporaryFile(dir=self.root, delete=False) as temp:
            staged = Path(temp.name)
            try:
                temp.write(svg)
                temp.close()
                staged.replace(path.with_suffix(".svg"))
            finally:
                staged.unlink(missing_ok=True)
        self.rendered[path] = source

    def _remove(self, path: Path):
        self.rendered.pop(path, None)
        path.with_suffix(".svg").unlink(missing_ok=True)

    def changed(self, logical: str):
        name = Path(logical)
        if name.parent != Path("tikz-graphs") or name.suffix != ".tex":
            return
        path = self.root / name.name
        with self.lock:
            if self.stopped():
                return
            source = path.read_bytes() if path.is_file() else None
            pending = self.pending.pop(path, None)
            if pending and pending[0] == source:
                self._save(path, *pending)
            elif source is None or self.rendered.get(path) != source:
                self._remove(path)

    def preview(self, path: Path, source: bytes, writer: bool) -> bytes:
        with self.lock:
            if self.stopped():
                raise ValueError("The note session has ended.")
            svg = path.with_suffix(".svg")
            cached = self.rendered.get(path) == source and svg.is_file()
            data = svg.read_bytes() if cached else None
        try:
            if data is None:
                data = render_graph(source, cancelled=self.stopped)
            png = preview_png(data, cancelled=self.stopped)
        except (ValueError, OSError):
            with self.lock:
                if (
                    not self.stopped()
                    and path.is_file()
                    and path.read_bytes() == source
                ):
                    self._remove(path)
                    self.notify()
            raise
        if not cached:
            with self.lock:
                if not self.stopped():
                    if path.is_file() and path.read_bytes() == source:
                        self._save(path, source, data)
                        self.notify()
                    elif writer:
                        # The callback can precede the FILE event on the other pipe.
                        self.pending[path] = (source, data)
        return png

    def finish(self):
        for path in self.root.iterdir():
            if self.cancelled():
                return
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix == ".svg":
                if not path.with_suffix(".tex").is_file():
                    path.unlink()
                continue
            if path.suffix != ".tex":
                path.unlink()
                continue
            source = path.read_bytes()
            if self.rendered.get(path) == source and path.with_suffix(".svg").is_file():
                continue
            try:
                svg = render_graph(source, cancelled=self.cancelled)
            except (OSError, ValueError):
                self._remove(path)
            else:
                if not self.cancelled():
                    self._save(path, source, svg)


def diagram_extension(lookup: Callable[[str], Diagrams | None]) -> AgentExtension:
    def render(context):
        params = context["parameters"]
        name = params.get("name")
        logical = f"tikz-graphs/{name}.tex"
        state = lookup(context["owner_session_id"])
        if (
            not state
            or not isinstance(name, str)
            or not name
            or "/" in name
            or "\\" in name
            or logical not in context["workspace"]
        ):
            return {
                "isError": True,
                "content": [{"type": "text", "text": "图源不存在．"}],
                "details": {},
            }
        path = Path(context["workspace"][logical])
        try:
            source = path.read_bytes()
        except OSError:
            return {
                "isError": True,
                "content": [{"type": "text", "text": "无法读取图源．"}],
                "details": {},
            }
        try:
            png = state.preview(
                state.root / f"{name}.tex",
                source,
                context["role"] in ("note_writer", "note_assistant"),
            )
        except (OSError, ValueError) as exc:
            return {
                "isError": True,
                "details": {"file": logical, "ok": False},
                "content": [
                    {
                        "type": "text",
                        "text": str(exc)
                        if isinstance(exc, ValueError)
                        else "无法保存示意图．",
                    }
                ],
            }
        return {
            "details": {"file": logical, "ok": True},
            "content": [
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(png).decode("ascii"),
                },
            ],
        }

    return AgentExtension(
        id="diagrams",
        roles=("note_writer", "note_assistant", "note_review"),
        tools=(
            AgentExtensionTool(
                name="render_tikz",
                description="渲染示意图．name 只填图源文件名，不含目录和扩展名．",
                parameters={
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                handler=render,
            ),
        ),
    )
