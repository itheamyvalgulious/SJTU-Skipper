from __future__ import annotations

import io
import json
import threading
import time
import wave
from contextlib import closing, contextmanager
from typing import Any

from websockets.exceptions import WebSocketException

from core.class_material import read_log
from core.plugin import Plugin, PluginContext
from core.scheduler import EOF, PhaseWorkspace, StepContext
from core.settings_spec import SettingsSpec, SettingType

from . import providers
from .client import DEFAULT_MAX_ATTEMPTS, STTEventType
from .errors import STTError
from .google_cloud import DEFAULT_LOCATION, DEFAULT_MODEL, MODEL_OPTIONS

_SETTING_SPECS = [
    SettingsSpec(
        key=f"stt.{key}",
        label=label,
        type=kind,
        default=default,
        group="STT",
        options=(
            providers.PROVIDER_OPTIONS
            if key == "provider"
            else MODEL_OPTIONS
            if key == "google.model"
            else ()
        ),
        section=section,
        order=order,
    )
    for key, label, kind, default, section, order in [
        ("enabled", "启用语音转写", SettingType.BOOL, True, "STT 提供方", 0),
        (
            "provider",
            "STT 提供方",
            SettingType.SELECT,
            "compatible",
            "STT 提供方",
            10,
        ),
        (
            "server_url",
            "服务地址",
            SettingType.STRING,
            "http://127.0.0.1:8766",
            "STT 提供方",
            20,
        ),
        (
            "google.credentials_json",
            "Google 凭据 JSON",
            SettingType.STRING,
            "",
            "STT 提供方",
            30,
        ),
        (
            "google.credentials_file",
            "凭据文件路径",
            SettingType.STRING,
            "",
            "STT 提供方",
            40,
        ),
        ("google.project_id", "项目 ID", SettingType.STRING, "", "STT 提供方", 50),
        (
            "google.location",
            "识别区域",
            SettingType.STRING,
            DEFAULT_LOCATION,
            "STT 提供方",
            60,
        ),
        ("chunk_seconds", "分片时长（秒）", SettingType.INT, 30, "语音转写", 100),
        (
            "google.model",
            "转写模型",
            SettingType.SELECT,
            DEFAULT_MODEL,
            "语音转写",
            110,
        ),
        ("language", "转写语言", SettingType.STRING, "Chinese", "语音转写", 120),
        (
            "google.language_code",
            "语言代码",
            SettingType.STRING,
            "cmn-Hans-CN",
            "语音转写",
            130,
        ),
        (
            "google.enable_punctuation",
            "自动标点",
            SettingType.BOOL,
            True,
            "语音转写",
            140,
        ),
        ("timeout", "请求超时（秒）", SettingType.FLOAT, 60.0, "请求限制", 200),
    ]
]
_SETTING_SPECS.append(
    SettingsSpec(
        key="stt.max_attempts",
        label="请求尝试上限（次）",
        type=SettingType.INT,
        default=DEFAULT_MAX_ATTEMPTS,
        group="STT",
        section="请求限制",
        order=210,
    )
)


class STTService:
    def __init__(self, plugin: STTPlugin) -> None:
        self._plugin = plugin

    def enabled(self) -> bool:
        return self._plugin.enabled()

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.run_stt_chunk(ctx, start, end)

    def run_stt_live(self, ctx: StepContext) -> None:
        self._plugin.run_stt_live(ctx)

    def get_feed(self, class_id: str) -> dict[str, Any]:
        return self._plugin.get_feed(class_id)


class STTPlugin(Plugin):
    id = "stt"
    requires = ("settings",)
    optional_requires = ("telemetry",)
    provides = ("stt",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()
        self._providers: set[Any] = set()
        self._register_settings()
        ctx.scheduler.register_pool(self.id, "stt", "语音转写", default_limit=2)
        ctx.register_service("stt", STTService(self))

    def teardown(self) -> None:
        with self._lock:
            active = tuple(self._providers)
        for provider in active:
            provider.close()

    def _setting(self, key: str) -> Any:
        return self._ctx.require("settings").get(key)

    def enabled(self) -> bool:
        return bool(self._setting("stt.enabled"))

    def _register_settings(self) -> None:
        settings = self._ctx.require("settings")
        for spec in _SETTING_SPECS:
            settings.register(spec)

    @contextmanager
    def _provider(self, ctx: StepContext):
        provider = providers.create_provider(
            str(self._setting("stt.provider")),
            get=self._setting,
            timeout=float(self._setting("stt.timeout")),
        )
        with self._lock:
            self._providers.add(provider)
        remove_cancel = ctx.on_cancel(provider.close)
        try:
            yield provider
        finally:
            remove_cancel()
            with self._lock:
                self._providers.discard(provider)
            provider.close()

    def _transcribe(
        self, ctx: StepContext, pcm: bytes, start: float, rate: int
    ) -> list[dict]:
        if ctx.is_cancelled() or not self.enabled() or not pcm:
            return []
        with self._provider(ctx) as provider:
            return self._batch(ctx, provider, (pcm,), start, rate)

    def _batch(self, ctx, provider, blocks, start, rate, publish=None, progress=None):
        seconds = min(
            float(provider.max_window), float(self._setting("stt.chunk_seconds"))
        )
        limit = max(1, int(seconds * rate)) * 2
        pending = bytearray()
        records = []

        def transcribe(data):
            nonlocal start
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(data)
            result = provider.transcribe(buffer.getvalue(), **provider.metadata(""))
            duration = len(data) / (rate * 2)
            if abs(float(result["duration_ms"]) / 1000 - duration) > 0.002:
                raise STTError("The STT service did not process the complete upload.")
            batch = []
            for segment in result["segments"]:
                lo = max(0, float(segment["start_ms"]) / 1000)
                hi = min(duration, float(segment["end_ms"]) / 1000)
                text = str(segment.get("text") or "").strip()
                if hi > lo and text:
                    batch.append({"start": start + lo, "end": start + hi, "text": text})
            if publish is None:
                records.extend(batch)
            else:
                publish(batch, end=start + duration)
            start += duration
            if progress is not None and not ctx.is_cancelled():
                progress(start)

        for block in blocks:
            if ctx.is_cancelled():
                return records
            pending.extend(block)
            while len(pending) >= limit and not ctx.is_cancelled():
                with memoryview(pending)[:limit] as data:
                    transcribe(data)
                del pending[:limit]
        if pending and not ctx.is_cancelled():
            transcribe(pending)
        return records

    def _stream(
        self,
        ctx,
        provider,
        blocks,
        start,
        *,
        offline,
        publish,
        stop_input,
        progress=None,
    ):
        stream = provider.stream(
            **provider.metadata(""), concurrency=1, offline=offline
        )
        timeout = float(self._setting("stt.timeout"))
        condition = threading.Condition()
        state = {
            "sent": start,
            "received": start,
            "processed": start,
            "done": False,
            "finishing": False,
        }
        errors = []
        stopped = threading.Event()
        last_activity = time.monotonic()

        def receive():
            nonlocal last_activity
            try:
                while not stopped.is_set() and not ctx.is_cancelled():
                    try:
                        event = stream.receive(timeout=0.1)
                    except TimeoutError:
                        continue
                    kind = event["type"]
                    if kind == STTEventType.DONE and not state["finishing"]:
                        raise STTError(
                            "The STT service finished before the audio ended."
                        )
                    if kind == STTEventType.FINAL:
                        lo = max(start, float(event["start_ms"]) / 1000)
                        hi = min(state["sent"], float(event["end_ms"]) / 1000)
                        text = str(event.get("text") or "").strip()
                        if hi > lo and text:
                            publish([{"start": lo, "end": hi, "text": text}])
                    processed = None
                    if kind in (STTEventType.PROGRESS, STTEventType.DONE):
                        processed = float(event["processed_ms"]) / 1000
                        if progress is not None:
                            progress(processed)
                    with condition:
                        last_activity = time.monotonic()
                        if kind == STTEventType.ACCEPTED:
                            state["received"] = float(event["received_ms"]) / 1000
                        elif processed is not None:
                            state["processed"] = processed
                        if kind == STTEventType.DONE:
                            state["done"] = True
                        condition.notify_all()
                    if kind == STTEventType.DONE:
                        return
            except Exception as exc:  # noqa: BLE001 - propagate receiver failures to the step
                with condition:
                    errors.append(exc)
                    condition.notify_all()
                stop_input()

        receiver = None
        try:
            stream.reset(round(start * 1000))
            receiver = threading.Thread(target=receive, name="stt-events")
            receiver.start()
            credit = 600 if offline else 1
            for block in blocks:
                for offset in range(0, len(block), 6400):
                    if ctx.is_cancelled():
                        return
                    frame = block[offset : offset + 6400]
                    with condition:
                        frame_end = state["sent"] + len(frame) / 32000
                        while frame_end > state["received"] + credit:
                            if errors or ctx.is_cancelled():
                                break
                            if time.monotonic() - last_activity >= timeout:
                                raise STTError(
                                    "The STT service stopped accepting audio."
                                )
                            condition.wait(0.1)
                        if errors:
                            raise errors[0]
                        if ctx.is_cancelled():
                            return
                        state["sent"] = frame_end
                    stream.send(frame)
            if ctx.is_cancelled():
                return
            with condition:
                state["finishing"] = True
            stream.finish()
            finish_started = time.monotonic()
            with condition:
                while not state["done"] and not errors and not ctx.is_cancelled():
                    remaining = (
                        max(finish_started, last_activity) + timeout - time.monotonic()
                    )
                    if remaining <= 0:
                        raise STTError("The STT service did not finish the stream.")
                    condition.wait(min(0.1, remaining))
                if errors:
                    raise errors[0]
                if (
                    not ctx.is_cancelled()
                    and state["processed"] < state["sent"] - 0.002
                ):
                    raise STTError(
                        "The STT service did not process the complete stream."
                    )
            return state["processed"]
        finally:
            stopped.set()
            provider.close_stream(stream)
            if receiver is not None:
                receiver.join()

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        duration = end - start

        def progress(processed):
            ctx.report_progress(processed - start, duration, "seconds")

        ctx.report_progress(0, duration, "seconds")

        def blocks():
            with ctx.workspace.path(f"audio/{ctx.step_id}.pcm").open("rb") as source:
                while not ctx.is_cancelled() and (block := source.read(65536)):
                    yield block

        records = []
        try:
            with closing(blocks()) as audio, self._provider(ctx) as provider:
                if provider.supports_stream:
                    self._stream(
                        ctx,
                        provider,
                        audio,
                        start,
                        offline=True,
                        publish=records.extend,
                        stop_input=lambda: None,
                        progress=progress,
                    )
                else:
                    records = self._batch(
                        ctx, provider, audio, start, 16000, progress=progress
                    )
        except (RuntimeError, OSError, WebSocketException) as exc:
            if ctx.is_cancelled():
                return
            records.clear()
            self._ctx.logger.warning("STT step %s failed: %s", ctx.step_id, exc)
            self._ctx.events.emit(
                "toast", level="error", message=f"{ctx.step_id}：{exc}"
            )
            ctx.report_progress(duration, duration, "seconds")
        self._write(ctx, f"stt/{ctx.step_id}.jsonl", records)

    def _write(
        self, ctx: StepContext, name: str, records: list[dict], *, notify=True
    ) -> None:
        path = ctx.workspace.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if notify:
            self._ctx.events.emit("stt.updated", class_id=ctx.class_id)

    def run_stt_live(self, ctx: StepContext) -> None:
        ctx.workspace.path("transcript.jsonl").write_text("", encoding="utf-8")
        channel = ctx.channel.channel("audio", maxsize=2)
        end = 0.0
        received = 0.0
        reported = 0.0
        progress_lock = threading.Lock()
        ctx.report_progress(0, 0, "seconds")

        def blocks():
            nonlocal received, reported
            while not ctx.is_cancelled():
                item = channel.get(ctx.cancel_event)
                if item is EOF:
                    with progress_lock:
                        ctx.report_progress(end, received, "seconds")
                    return
                with progress_lock:
                    received += len(item["pcm"]) / 32000
                    if received - reported >= 0.5:
                        ctx.report_progress(end, received, "seconds")
                        reported = received
                yield item["pcm"]

        def progress(processed):
            nonlocal end
            with progress_lock:
                end = max(end, processed)
                ctx.report_progress(end, received, "seconds")
            ctx.workspace.commit(("transcript.jsonl",))
            self._ctx.events.emit(
                "stt.updated", class_id=ctx.class_id, end=end, final=False
            )

        def publish(records, *, end=None):
            self._write(ctx, "transcript.jsonl", records, notify=False)
            if end is not None:
                progress(end)

        audio = blocks()
        while not ctx.is_cancelled():
            offset = received
            try:
                with self._provider(ctx) as provider:
                    if provider.supports_stream:
                        self._stream(
                            ctx,
                            provider,
                            audio,
                            offset,
                            offline=False,
                            publish=publish,
                            stop_input=lambda: None,
                            progress=progress,
                        )
                    else:
                        self._batch(
                            ctx, provider, audio, offset, 16000, publish=publish
                        )
                break
            except (RuntimeError, OSError, WebSocketException) as exc:
                if ctx.is_cancelled():
                    return
                self._ctx.logger.warning("STT live stream failed: %s", exc)
                self._ctx.events.emit(
                    "toast", level="error", message=f"{ctx.step_id}：{exc}"
                )
                if received == offset and next(audio, None) is None:
                    break
                progress(received)
        if not ctx.is_cancelled():
            ctx.workspace.commit(("transcript.jsonl",))
            self._ctx.events.emit(
                "stt.updated", class_id=ctx.class_id, end=end, final=True
            )

    def get_feed(self, class_id: str) -> dict[str, Any]:
        workspace = PhaseWorkspace(self._ctx.data_dir, class_id, "prepare")
        records = read_log(workspace.resolve("transcript.jsonl"))
        if not records:
            for name in workspace.list_files():
                if name.startswith("stt/") and name.endswith(".jsonl"):
                    records.extend(read_log(workspace.resolve(name)))
        records.sort(key=lambda item: float(item.get("start") or 0))
        return {"class_id": class_id, "entries": records, "items": records}


__all__ = ["STTPlugin"]
