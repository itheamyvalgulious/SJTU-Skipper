from __future__ import annotations

import posixpath
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


class PoolDefinition(BaseModel):
    id: str
    title: str
    default_limit: int
    owner: str


class PhaseKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    class_id: str
    phase: str

    @field_validator("class_id", "phase")
    @classmethod
    def validate_component(cls, value: str) -> str:
        if (
            not value
            or value in {".", ".."}
            or any(char in value for char in ("/", "\\", "\0"))
        ):
            raise ValueError("Class and phase names must be single path components")
        return value


def normalize_rel_path(path: str) -> str:
    if not path or path.startswith("/"):
        raise ValueError("path must be a non-empty relative POSIX path")
    normalized = posixpath.normpath(path)
    if normalized in (".", "..") or normalized.startswith("../"):
        raise ValueError("path must remain inside its root")
    return normalized


class FileSpec(BaseModel):
    phase: str
    path: str

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return normalize_rel_path(value)


class CancellationEvent(threading.Event):
    def __init__(self) -> None:
        super().__init__()
        self._callbacks: list[Callable[[], None]] = []
        self._callback_lock = threading.Lock()

    def on_cancel(self, callback: Callable[[], None]) -> Callable[[], None]:
        with self._callback_lock:
            self._callbacks.append(callback)
            cancelled = self.is_set()
        if cancelled:
            callback()

        def remove() -> None:
            with self._callback_lock:
                self._callbacks.remove(callback)

        return remove

    def set(self) -> None:
        with self._callback_lock:
            if self.is_set():
                return
            super().set()
            callbacks = tuple(self._callbacks)
        for callback in callbacks:
            callback()


class PhaseResources:
    def __init__(self) -> None:
        self.cancel_event = CancellationEvent()
        self._lock = threading.Lock()
        self._stack = ExitStack()
        self._values: dict[Any, Any] = {}
        self._closed = False

    def acquire[T](
        self, key: Any, factory: Callable[[], AbstractContextManager[T]]
    ) -> T:
        with self._lock:
            if self._closed or self.cancel_event.is_set():
                raise RuntimeError("Phase run is cancelled")
            if key not in self._values:
                self._values[key] = self._stack.enter_context(factory())
            return self._values[key]

    def finish(self, *, success: bool) -> None:
        with self._lock:
            self._closed = True
            self._values.clear()
        if success:
            self._stack.__exit__(None, None, None)
        else:
            error = RuntimeError("Phase run did not complete")
            try:
                self.cancel_event.set()
            finally:
                self._stack.__exit__(type(error), error, None)


class ProcessError(subprocess.CalledProcessError):
    def __str__(self) -> str:
        detail = self.stderr.decode("utf-8", "replace").strip() if self.stderr else ""
        return f"{super().__str__()}\n{detail}" if detail else super().__str__()


class ProgressValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    completed: float
    total: float | None = None
    unit: str | None = None


class SchedulerProgress(BaseModel):
    model_config = ConfigDict(frozen=True)

    class_id: str
    phase: str
    target: Literal["step", "phase", "initialization"]
    progress: ProgressValue
    group_id: str | None = None
    step_id: str | None = None
    name: str | None = None


@dataclass
class ProgressContext:
    _progress_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )
    _last_progress: float = field(default=0.0, init=False, repr=False)

    def report_progress(self, completed, total=None, unit=None) -> None:
        with self._progress_lock:
            now = time.monotonic()
            if now - self._last_progress < 0.5 and not (
                total is not None and completed >= total
            ):
                return
            self._last_progress = now
            progress = {"completed": completed}
            if total is not None:
                progress["total"] = total
            if unit is not None:
                progress["unit"] = unit
            if self.progress_reporter is not None:
                self.progress_reporter(progress)

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def on_cancel(self, callback: Callable[[], None]) -> Callable[[], None]:
        return self.cancel_event.on_cancel(callback)

    def run_process(self, command: list[str]):
        if self.is_cancelled():
            raise RuntimeError("Phase run is cancelled")

        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

        def cancel() -> None:
            if process.poll() is None:
                process.kill()

        remove = self.on_cancel(cancel)
        try:
            stdout, stderr = process.communicate()
            if process.returncode:
                raise ProcessError(process.returncode, command, stdout, stderr)
            return subprocess.CompletedProcess(
                command, process.returncode, stdout, stderr
            )
        finally:
            remove()


@dataclass
class PreparationContext(ProgressContext):
    class_id: str
    phase: str
    cancel_event: CancellationEvent
    runtime: Any = None
    progress_reporter: Callable | None = None
    stage_reporter: Callable | None = None

    def set_stage(self, stage: str) -> None:
        with self._progress_lock:
            self._last_progress = 0.0
            if self.stage_reporter is not None:
                self.stage_reporter(stage)


@dataclass
class StepContext(ProgressContext):
    class_id: str
    phase: str
    step_id: str
    group_id: str
    workspace: Any
    channel: Any
    cancel_event: threading.Event
    runtime: Any = None
    resources: PhaseResources | None = None
    progress_reporter: Callable | None = None
    quota: Mapping[str, int] = field(default_factory=dict)


@dataclass
class StepSpec:
    id: str
    runner: Callable[[StepContext], None]
    reads: tuple[FileSpec, ...] = ()
    writes: tuple[str, ...] = ()
    quota_fn: Callable[[StepContext], Mapping[str, int]] | None = None
    title: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.writes = tuple(FileSpec(phase="", path=path).path for path in self.writes)


@dataclass
class StepGroupSpec:
    id: str
    steps: tuple[StepSpec, ...]
    depends_on: tuple[str, ...] = ()


class StepRecord(BaseModel):
    id: str
    state: TaskState = TaskState.PENDING
    reads: list[FileSpec] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    quota: dict[str, int] = Field(default_factory=dict)
    error: str | None = None
    agent_session_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class StepGroupRecord(BaseModel):
    id: str
    depends_on: list[str] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    steps: list[StepRecord] = Field(default_factory=list)


class PhaseRecord(BaseModel):
    class_id: str
    phase: str
    depends_on: list[str] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    groups: list[StepGroupRecord] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class SchedulerStateSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseRecord] = Field(default_factory=list)
