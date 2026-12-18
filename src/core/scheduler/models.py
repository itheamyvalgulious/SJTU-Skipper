from __future__ import annotations

import logging
import posixpath
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
)

from core.context import validate_user_id

if TYPE_CHECKING:
    from .telemetry import SchedulerTelemetry


def _validate_single_component(value: str, label: str = "Component") -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in {".", ".."}
        or any(char in value for char in ("/", "\\", "\0"))
    ):
        raise ValueError(f"{label} must be a safe single path component")
    return value


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


class StepOutcome(StrEnum):
    RETRY = "retry"
    SKIP = "skip"
    WARNING = "warning"


class PoolDefinition(BaseModel):
    id: str
    title: str
    default_limit: int
    owner: str


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["class", "course"] = "class"
    id: str

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _validate_single_component(value, "Scope id")


_UserId = Annotated[str, AfterValidator(validate_user_id)]


class PhaseRef(BaseModel):
    scope: Scope
    phase: str

    @field_validator("phase")
    @classmethod
    def validate_phase_name(cls, value: str) -> str:
        return _validate_single_component(value, "Phase name")


class _PhaseIdentity(PhaseRef):
    user_id: _UserId

    @computed_field  # type: ignore[prop-decorator]
    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None


class PhaseKey(_PhaseIdentity):
    model_config = ConfigDict(frozen=True)


class PhaseDep(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: PhaseKey
    mode: Literal["hard", "await"] = "hard"


def normalize_rel_path(path: str) -> str:
    if not path or path.startswith("/") or "\\" in path or "\0" in path:
        raise ValueError("path must be a non-empty relative POSIX path")
    normalized = posixpath.normpath(path)
    if normalized in (".", "..") or normalized.startswith("../"):
        raise ValueError("path must remain inside its root")
    return normalized


class FileSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    phase: str
    path: str
    scope: Scope | None = None

    @field_validator("phase")
    @classmethod
    def validate_phase(cls, value: str) -> str:
        return _validate_single_component(value, "Phase name")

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
            self._notify(callback)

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
            self._notify(callback)

    @staticmethod
    def _notify(callback: Callable[[], None]) -> None:
        try:
            callback()
        except Exception:
            logging.getLogger(__name__).exception("Cancellation callback failed")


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
            if self._closed:
                return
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


class SchedulerProgress(_PhaseIdentity):
    model_config = ConfigDict(frozen=True)

    target: Literal["step", "phase", "initialization"]
    progress: ProgressValue
    group_id: str | None = None
    step_id: str | None = None
    name: str | None = None


@dataclass
class ProgressContext:
    user_id: str
    scope: Scope
    phase: str
    _progress_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )
    _last_progress: float = field(default=0.0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.user_id = validate_user_id(self.user_id)
        if not isinstance(self.scope, Scope):
            raise TypeError("Expected a Scope")

    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None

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
    cancel_event: CancellationEvent
    runtime: Any = None
    progress_reporter: Callable | None = None
    stage_reporter: Callable[[str], None] | None = None

    def set_stage(self, stage: str) -> None:
        with self._progress_lock:
            self._last_progress = 0.0
            if self.stage_reporter is not None:
                self.stage_reporter(stage)


@dataclass
class StepContext(ProgressContext):
    step_id: str
    group_id: str
    workspace: Any
    channel: Any
    cancel_event: CancellationEvent
    runtime: Any = None
    resources: PhaseResources | None = None
    progress_reporter: Callable | None = None
    quota: Mapping[str, int] = field(default_factory=dict)
    observer: SchedulerTelemetry | None = None
    # Informational only. A completed step may legitimately produce no text.
    result_status: str | None = None

    def report_outcome(self, outcome: StepOutcome, *, reason: str) -> None:
        if self.observer is not None:
            self.observer.report(self, outcome, reason)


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
        _validate_single_component(self.id, "Step id")
        normalized_writes: list[str] = []
        for item in self.writes:
            if not isinstance(item, str):
                raise TypeError(
                    "StepSpec.writes requires relative paths in the phase workspace"
                )
            normalized_writes.append(normalize_rel_path(item))
        self.writes = tuple(normalized_writes)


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


class PhaseRecord(_PhaseIdentity):
    depends_on: list[PhaseDep] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    groups: list[StepGroupRecord] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)

    @property
    def key(self) -> PhaseKey:
        return PhaseKey(user_id=self.user_id, scope=self.scope, phase=self.phase)


class SchedulerStateSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: dict[_UserId, list[PhaseKey]] = Field(default_factory=dict)
    phases: list[PhaseRecord] = Field(default_factory=list)


class UserSchedulerSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseRecord] = Field(default_factory=list)
