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

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from core.context import get_current_user_id, validate_user_id


def _validate_single_component(value: str, label: str = "Component") -> str:
    if (
        not value
        or value in {".", ".."}
        or any(char in value for char in ("/", "\\", "\0"))
    ):
        raise ValueError(f"{label} must be a safe single path component")
    return value


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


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


def _coerce_scope_arg(value: Scope | str) -> Scope:
    if isinstance(value, Scope):
        return value
    return Scope(kind="class", id=str(value))


class PhaseKey(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str
    scope: Scope
    phase: str

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_or_partial(cls, data: Any) -> Any:
        if isinstance(data, PhaseKey):
            return data
        if isinstance(data, Mapping):
            raw = dict(data)
            if not raw.get("user_id"):
                raw["user_id"] = get_current_user_id()
            if "scope" not in raw or raw["scope"] is None:
                if "class_id" in raw and raw["class_id"]:
                    raw["scope"] = Scope(kind="class", id=str(raw["class_id"]))
                elif "course_id" in raw and raw["course_id"]:
                    raw["scope"] = Scope(kind="course", id=str(raw["course_id"]))
            raw.pop("class_id", None)
            raw.pop("course_id", None)
            return raw
        return data

    @field_validator("user_id")
    @classmethod
    def validate_uid(cls, value: str) -> str:
        return validate_user_id(value)

    @field_validator("phase")
    @classmethod
    def validate_phase_name(cls, value: str) -> str:
        return _validate_single_component(value, "Phase name")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None


class PhaseDep(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: PhaseKey
    mode: Literal["hard", "await"] = "hard"


def normalize_rel_path(path: str) -> str:
    if not path or path.startswith("/"):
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

    user_id: str
    scope: Scope
    phase: str
    target: Literal["step", "phase", "initialization"]
    progress: ProgressValue
    group_id: str | None = None
    step_id: str | None = None
    name: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None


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


@dataclass(init=False)
class PreparationContext(ProgressContext):
    user_id: str
    scope: Scope
    phase: str
    cancel_event: CancellationEvent
    runtime: Any
    progress_reporter: Callable | None
    stage_reporter: Callable | None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__()
        kw = dict(kwargs)
        # Support both (user_id, scope, phase, cancel_event, ...) and
        # legacy (scope_or_class_id, phase, cancel_event, ...)
        if len(args) >= 3 and callable(getattr(args[2], "is_set", None)):
            uid = validate_user_id(str(kw.pop("user_id", None) or get_current_user_id()))
            scope_raw = args[0]
            phase = str(args[1])
            cancel_event = args[2]
            rem = args[3:]
            runtime = rem[0] if len(rem) > 0 else kw.pop("runtime", None)
            progress_reporter = (
                rem[1] if len(rem) > 1 else kw.pop("progress_reporter", None)
            )
            stage_reporter = (
                rem[2] if len(rem) > 2 else kw.pop("stage_reporter", None)
            )
        elif args:
            uid = validate_user_id(str(args[0]))
            scope_raw = args[1] if len(args) > 1 else kw.pop("scope", kw.pop("class_id", ""))
            phase = str(args[2] if len(args) > 2 else kw.pop("phase"))
            cancel_event = args[3] if len(args) > 3 else kw.pop("cancel_event")
            rem = args[4:]
            runtime = rem[0] if len(rem) > 0 else kw.pop("runtime", None)
            progress_reporter = (
                rem[1] if len(rem) > 1 else kw.pop("progress_reporter", None)
            )
            stage_reporter = (
                rem[2] if len(rem) > 2 else kw.pop("stage_reporter", None)
            )
        else:
            uid = validate_user_id(str(kw.pop("user_id", None) or get_current_user_id()))
            scope_raw = kw.pop("scope", None) or kw.pop("class_id")
            phase = str(kw.pop("phase"))
            cancel_event = kw.pop("cancel_event")
            runtime = kw.pop("runtime", None)
            progress_reporter = kw.pop("progress_reporter", None)
            stage_reporter = kw.pop("stage_reporter", None)
        if kw:
            raise TypeError(f"Unexpected keyword arguments: {sorted(kw)}")
        self.user_id = uid
        self.scope = _coerce_scope_arg(scope_raw)
        self.phase = phase
        self.cancel_event = cancel_event
        self.runtime = runtime
        self.progress_reporter = progress_reporter
        self.stage_reporter = stage_reporter

    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None

    def set_stage(self, stage: str) -> None:
        with self._progress_lock:
            self._last_progress = 0.0
            if self.stage_reporter is not None:
                self.stage_reporter(stage)


@dataclass(init=False)
class StepContext(ProgressContext):
    user_id: str
    scope: Scope
    phase: str
    step_id: str
    group_id: str
    workspace: Any
    channel: Any
    cancel_event: threading.Event
    runtime: Any
    resources: PhaseResources | None
    progress_reporter: Callable | None
    quota: Mapping[str, int]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__()
        kw = dict(kwargs)
        # Distinguish 8-arg (user_id, scope, phase, step_id, group_id, workspace, channel, cancel_event, ...)
        # from legacy 7-arg (scope_or_class_id, phase, step_id, group_id, workspace, channel, cancel_event, ...).
        is_legacy_pos = len(args) >= 7 and callable(getattr(args[6], "is_set", None)) and not (
            len(args) >= 8 and callable(getattr(args[7], "is_set", None))
        )
        if is_legacy_pos:
            ws = args[4]
            inferred_uid = getattr(ws, "user_id", None)
            uid = validate_user_id(
                str(kw.pop("user_id", None) or inferred_uid or get_current_user_id())
            )
            scope_raw = args[0]
            phase = str(args[1])
            step_id = str(args[2])
            group_id = str(args[3])
            workspace = ws
            channel = args[5]
            cancel_event = args[6]
            rem = args[7:]
        elif args:
            uid = validate_user_id(str(args[0]))
            scope_raw = args[1] if len(args) > 1 else kw.pop("scope", kw.pop("class_id", ""))
            phase = str(args[2] if len(args) > 2 else kw.pop("phase"))
            step_id = str(args[3] if len(args) > 3 else kw.pop("step_id"))
            group_id = str(args[4] if len(args) > 4 else kw.pop("group_id"))
            workspace = args[5] if len(args) > 5 else kw.pop("workspace")
            channel = args[6] if len(args) > 6 else kw.pop("channel")
            cancel_event = args[7] if len(args) > 7 else kw.pop("cancel_event")
            rem = args[8:]
        else:
            ws = kw.get("workspace")
            inferred_uid = getattr(ws, "user_id", None)
            uid = validate_user_id(
                str(kw.pop("user_id", None) or inferred_uid or get_current_user_id())
            )
            scope_raw = kw.pop("scope", None) or kw.pop("class_id")
            phase = str(kw.pop("phase"))
            step_id = str(kw.pop("step_id"))
            group_id = str(kw.pop("group_id"))
            workspace = kw.pop("workspace")
            channel = kw.pop("channel")
            cancel_event = kw.pop("cancel_event")
            rem = ()
        runtime = rem[0] if len(rem) > 0 else kw.pop("runtime", None)
        resources = rem[1] if len(rem) > 1 else kw.pop("resources", None)
        progress_reporter = (
            rem[2] if len(rem) > 2 else kw.pop("progress_reporter", None)
        )
        quota = rem[3] if len(rem) > 3 else kw.pop("quota", {})
        if kw:
            raise TypeError(f"Unexpected keyword arguments: {sorted(kw)}")
        self.user_id = uid
        self.scope = _coerce_scope_arg(scope_raw)
        self.phase = phase
        self.step_id = step_id
        self.group_id = group_id
        self.workspace = workspace
        self.channel = channel
        self.cancel_event = cancel_event
        self.runtime = runtime
        self.resources = resources
        self.progress_reporter = progress_reporter
        self.quota = quota

    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None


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
        normalized_writes: list[str] = []
        for item in self.writes:
            if not isinstance(item, str):
                raise TypeError(
                    "StepSpec.writes only accepts relative paths inside the current (user_id, scope, phase)"
                )
            normalized_writes.append(FileSpec(phase="", path=item).path)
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


class PhaseRecord(BaseModel):
    user_id: str
    scope: Scope
    phase: str
    depends_on: list[PhaseDep] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    groups: list[StepGroupRecord] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def normalize_record(cls, data: Any) -> Any:
        if isinstance(data, PhaseRecord):
            return data
        if isinstance(data, Mapping):
            raw = dict(data)
            uid = str(raw.get("user_id") or get_current_user_id())
            raw["user_id"] = uid
            if "scope" not in raw or raw["scope"] is None:
                if "class_id" in raw and raw["class_id"]:
                    raw["scope"] = Scope(kind="class", id=str(raw["class_id"]))
                elif "course_id" in raw and raw["course_id"]:
                    raw["scope"] = Scope(kind="course", id=str(raw["course_id"]))
            scope = (
                raw["scope"]
                if isinstance(raw.get("scope"), Scope)
                else Scope.model_validate(raw["scope"])
            )
            raw["scope"] = scope
            raw.pop("class_id", None)
            raw.pop("course_id", None)
            deps = []
            for dep in raw.get("depends_on") or ():
                if isinstance(dep, PhaseDep):
                    deps.append(dep)
                elif isinstance(dep, str):
                    deps.append(
                        PhaseDep(
                            key=PhaseKey(user_id=uid, scope=scope, phase=dep),
                            mode="hard",
                        )
                    )
                elif isinstance(dep, PhaseKey):
                    deps.append(
                        PhaseDep(
                            key=dep,
                            mode="hard" if dep.scope == scope else "await",
                        )
                    )
                else:
                    deps.append(PhaseDep.model_validate(dep))
            raw["depends_on"] = deps
            return raw
        return data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def class_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "class" else None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def course_id(self) -> str | None:
        return self.scope.id if self.scope.kind == "course" else None

    @property
    def key(self) -> PhaseKey:
        return PhaseKey(user_id=self.user_id, scope=self.scope, phase=self.phase)


class SchedulerStateSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: dict[str, list[PhaseKey]] = Field(default_factory=dict)
    phases: list[PhaseRecord] = Field(default_factory=list)


class UserSchedulerSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseRecord] = Field(default_factory=list)
