"""Keep a read-only timeline for one video run."""

from __future__ import annotations

import threading
from collections import Counter
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from time import monotonic

from opentelemetry import trace
from opentelemetry.trace import StatusCode

from core.agent_types import ExecutionBlockStatus as Status
from core.scheduler import StepContext, StepOutcome
from core.scheduler.telemetry import task_context


class LogBlock:
    def __init__(self, log: GenerationLog | None, stage: str, model: bool):
        self.log = log
        self.stage = stage
        self.model = model
        self.scene = _scene.get()
        self.status = Status.RUNNING
        self.diagnostic: str | None = None
        self.seconds = None
        self.parts: list[str] = []
        self.started = monotonic()
        self.id = ""
        self.version = 0
        self.attempt = 0

    def append(self, delta: str) -> None:
        if not delta or not self.log:
            return
        with self.log.lock:
            if self.seconds is not None:
                return
            first = self.status == Status.RUNNING
            self.status = Status.STREAMING
            self.parts.append(delta)
            self.log.changed(self)
        self.log.notify(immediate=first)

    def finish(self, text: str) -> None:
        if self.log:
            with self.log.lock:
                if self.seconds is None:
                    self.parts = [text]
                    self.log.changed(self)

    def snapshot(self) -> dict:
        text = "".join(self.parts)
        if len(self.parts) > 1:
            self.parts = [text]
        return {
            "id": self.id,
            "kind": "text" if self.model else "activity",
            "name": self.stage,
            "scene_id": self.scene,
            "status": self.status,
            "text": text,
            "seconds": self.seconds,
            "error": self.diagnostic,
        }


class SceneState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    CACHED = "cached"


class GenerationLog:
    def __init__(self, ctx: StepContext, run_id: str, events):
        self.ctx = ctx
        self.run_id = run_id
        self.events = events
        self.lock = threading.Lock()
        self.blocks: list[LogBlock] = []
        self.attempts = Counter()
        self.cursor = 0
        self.timer = None
        self.last = 0.0
        self.closed = False
        self.scenes: dict[str, dict] = {}
        self._archives: dict[str, dict] = {}

    def reset_scenes(self, scenes):
        with self.lock:
            self.scenes = {
                s["id"]: {"state": SceneState.PENDING, "session_id": None}
                for s in scenes
            }
            self._archives.clear()
            self.cursor += 1
        self.notify()

    def set_scene(
        self,
        scene_id: str,
        state: SceneState,
        session_id: str | None = None,
        *,
        archive: dict | None = None,
    ) -> None:
        with self.lock:
            self.scenes[scene_id] = {"state": state, "session_id": session_id}
            if archive is None:
                self._archives.pop(scene_id, None)
            else:
                self._archives[scene_id] = archive
            self.cursor += 1
        self.notify()

    def archive(self, scene_id, session_id):
        with self.lock:
            if self.scenes[scene_id]["session_id"] != session_id:
                raise KeyError(session_id)
            return self._archives[scene_id]

    def changed(self, block: LogBlock):
        self.cursor += 1
        block.version = self.cursor

    def start(self, block: LogBlock, work: bool):
        with self.lock:
            self.blocks.append(block)
            block.id = str(len(self.blocks))
            if work:
                key = block.scene, block.stage
                self.attempts[key] += 1
                block.attempt = self.attempts[key]
            self.changed(block)
        self.notify()

    def snapshot(self, after: int = 0) -> dict:
        with self.lock:
            return {
                "run_id": self.run_id,
                "cursor": self.cursor,
                "scenes": self.scenes.copy(),
                "blocks": [b.snapshot() for b in self.blocks if b.version > after],
            }

    def notify(self, *, immediate=True, close=False):
        with self.lock:
            if self.closed:
                return
            now = monotonic()
            if not immediate and now - self.last < 0.1:
                if not self.timer:
                    self.timer = threading.Timer(0.1 - (now - self.last), self.notify)
                    self.timer.daemon = True
                    self.timer.start()
                return
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.last = now
            self.closed = close
        self.events.emit(
            "manim.log.updated",
            user_id=self.ctx.user_id,
            class_id=self.ctx.scope.id,
            run_id=self.run_id,
        )


_log: ContextVar[GenerationLog | None] = ContextVar("manim_log", default=None)
_scene: ContextVar[str | None] = ContextVar("manim_scene", default=None)


def current_log() -> GenerationLog | None:
    return _log.get()


@contextmanager
def capture(log: GenerationLog):
    token = _log.set(log)
    try:
        yield
    finally:
        _log.reset(token)
        log.notify(close=True)


@contextmanager
def scene_scope(scene_id: str):
    token = _scene.set(scene_id)
    try:
        yield
    finally:
        _scene.reset(token)


def report(outcome: StepOutcome, reason: str) -> None:
    if log := _log.get():
        log.ctx.report_outcome(outcome, reason=reason)


def cache(stage: str, hit: bool) -> None:
    log = _log.get()
    if log and log.ctx.observer:
        log.ctx.observer.manim_cache.add(
            1,
            {
                "sjtu_skipper.stage": stage,
                "sjtu_skipper.result": "hit" if hit else "miss",
            },
        )


@contextmanager
def activity(stage: str, *, model: bool = False, work: bool = True):
    log = _log.get()
    block = LogBlock(log, stage, model)
    if not log:
        yield block
        return
    log.start(block, work)
    observer = log.ctx.observer if work else None
    span = None
    if observer:
        attrs = {
            "sjtu_skipper.stage": stage,
            "sjtu_skipper.block_id": block.id,
            "sjtu_skipper.attempt": block.attempt,
        }
        if block.scene:
            attrs["sjtu_skipper.scene_id"] = block.scene
        span = observer.scope.start_span("manim.activity", attributes=attrs)
    error = None
    try:
        with task_context(log.ctx.phase, stage):
            if span is None:
                yield block
            else:
                with trace.use_span(
                    span, record_exception=False, set_status_on_exception=False
                ):
                    yield block
    except BaseException as exc:
        error = exc
        raise
    finally:
        cancelled = isinstance(error, CancelledError) or log.ctx.is_cancelled()
        with log.lock:
            block.seconds = monotonic() - block.started
            if cancelled:
                block.status = Status.CANCELLED
            elif error is not None:
                block.status = Status.FAILED
                if not block.diagnostic:
                    block.diagnostic = (
                        "请求超时"
                        if isinstance(error, TimeoutError)
                        else type(error).__name__
                    )
            else:
                block.status = Status.COMPLETED
            log.changed(block)
        if span is not None:
            outcome = (
                "success" if block.status == Status.COMPLETED else block.status.value
            )
            if block.status == Status.FAILED:
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", type(error).__name__)
            span.set_attribute("sjtu_skipper.outcome", outcome)
            span.end()
            observer.manim_duration.record(
                block.seconds,
                {"sjtu_skipper.stage": stage, "sjtu_skipper.outcome": outcome},
            )
        log.notify()


def record(stage: str, text: str) -> None:
    with activity(stage, work=False) as block:
        block.finish(text)
