from __future__ import annotations

import io
import json
import logging
import threading
import time
import wave
from contextlib import closing, contextmanager
from typing import Any

from websockets.exceptions import WebSocketException

from core.class_material import read_log
from core.context import user_context
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext
from core.scheduler import EOF, PhaseWorkspace, StepContext, StepOutcome
from core.settings_spec import SettingsSpec, SettingType

from . import providers
from .aliyun_bailian import (
    DEFAULT_BASE_URL as ALIYUN_DEFAULT_BASE_URL,
)
from .aliyun_bailian import (
    DEFAULT_MODEL as ALIYUN_DEFAULT_MODEL,
)
from .aliyun_bailian import (
    MODEL_OPTIONS as ALIYUN_MODEL_OPTIONS,
)
from .client import DEFAULT_MAX_ATTEMPTS, DEFAULT_SERVER_URL, STTEventType
from .errors import STTError
from .google_cloud import DEFAULT_LOCATION, DEFAULT_MODEL, MODEL_OPTIONS
from .tencent_cloud import (
    DEFAULT_ENDPOINT as TENCENT_DEFAULT_ENDPOINT,
)
from .tencent_cloud import (
    DEFAULT_ENGINE_MODEL_TYPE as TENCENT_DEFAULT_MODEL,
)
from .tencent_cloud import (
    DEFAULT_POLL_INTERVAL as TENCENT_DEFAULT_POLL_INTERVAL,
)
from .tencent_cloud import (
    ENGINE_MODEL_OPTIONS as TENCENT_MODEL_OPTIONS,
)

_SETTING_SPECS: list[SettingsSpec] = [
    SettingsSpec(
        key="stt.enabled",
        label="启用语音转写",
        type=SettingType.BOOL,
        default=True,
        group="STT",
        section="STT 提供方",
        order=0,
    ),
    SettingsSpec(
        key="stt.use_personal",
        label="使用个人 STT 配置",
        type=SettingType.BOOL,
        default=False,
        group="STT",
        section="STT 提供方",
        order=5,
    ),
    SettingsSpec(
        key="stt.provider",
        label="STT 提供方",
        type=SettingType.SELECT,
        default="compatible",
        group="STT",
        options=providers.PROVIDER_OPTIONS,
        section="STT 提供方",
        order=10,
    ),
    SettingsSpec(
        key="stt.server_url",
        label="服务地址",
        type=SettingType.STRING,
        default=DEFAULT_SERVER_URL,
        group="STT",
        section="STT 提供方",
        order=20,
        visible_when=("stt.provider", ("compatible",)),
        scope="server",
    ),
    SettingsSpec(
        key="stt.api_key",
        label="服务 API Key",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=25,
        visible_when=("stt.provider", ("compatible",)),
    ),
    SettingsSpec(
        key="stt.google.credentials_json",
        label="Google 凭据 JSON",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=30,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.google.credentials_file",
        label="凭据文件路径",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=40,
        visible_when=("stt.provider", ("google",)),
        scope="server",
    ),
    SettingsSpec(
        key="stt.google.project_id",
        label="项目 ID",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=50,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.google.location",
        label="识别区域",
        type=SettingType.STRING,
        default=DEFAULT_LOCATION,
        group="STT",
        section="STT 提供方",
        order=60,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.aliyun.api_key",
        label="阿里百炼 DashScope API Key",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=70,
        visible_when=("stt.provider", ("aliyun_paraformer",)),
    ),
    SettingsSpec(
        key="stt.aliyun.base_url",
        label="阿里百炼服务地址",
        type=SettingType.STRING,
        default=ALIYUN_DEFAULT_BASE_URL,
        group="STT",
        section="STT 提供方",
        order=75,
        visible_when=("stt.provider", ("aliyun_paraformer",)),
    ),
    SettingsSpec(
        key="stt.tencent.secret_id",
        label="腾讯云 SecretId",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=80,
        visible_when=("stt.provider", ("tencent_asr",)),
    ),
    SettingsSpec(
        key="stt.tencent.secret_key",
        label="腾讯云 SecretKey",
        type=SettingType.STRING,
        default="",
        group="STT",
        section="STT 提供方",
        order=85,
        visible_when=("stt.provider", ("tencent_asr",)),
    ),
    SettingsSpec(
        key="stt.tencent.endpoint",
        label="腾讯云 ASR 接入地址",
        type=SettingType.STRING,
        default=TENCENT_DEFAULT_ENDPOINT,
        group="STT",
        section="STT 提供方",
        order=90,
        visible_when=("stt.provider", ("tencent_asr",)),
    ),
    SettingsSpec(
        key="stt.chunk_seconds",
        label="分片时长（秒）",
        type=SettingType.INT,
        default=30,
        group="STT",
        section="语音转写",
        order=100,
        scope="server",
    ),
    SettingsSpec(
        key="stt.google.model",
        label="转写模型",
        type=SettingType.SELECT,
        default=DEFAULT_MODEL,
        group="STT",
        options=MODEL_OPTIONS,
        section="语音转写",
        order=110,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.aliyun.model",
        label="百炼 Paraformer 模型",
        type=SettingType.SELECT,
        default=ALIYUN_DEFAULT_MODEL,
        group="STT",
        options=ALIYUN_MODEL_OPTIONS,
        section="语音转写",
        order=115,
        visible_when=("stt.provider", ("aliyun_paraformer",)),
    ),
    SettingsSpec(
        key="stt.tencent.engine_model_type",
        label="腾讯云引擎模型类型",
        type=SettingType.SELECT,
        default=TENCENT_DEFAULT_MODEL,
        group="STT",
        options=TENCENT_MODEL_OPTIONS,
        section="语音转写",
        order=118,
        visible_when=("stt.provider", ("tencent_asr",)),
    ),
    SettingsSpec(
        key="stt.language",
        label="转写语言",
        type=SettingType.STRING,
        default="Chinese",
        group="STT",
        section="语音转写",
        order=120,
    ),
    SettingsSpec(
        key="stt.google.language_code",
        label="语言代码",
        type=SettingType.STRING,
        default="cmn-Hans-CN",
        group="STT",
        section="语音转写",
        order=130,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.google.enable_punctuation",
        label="自动标点",
        type=SettingType.BOOL,
        default=True,
        group="STT",
        section="语音转写",
        order=140,
        visible_when=("stt.provider", ("google",)),
    ),
    SettingsSpec(
        key="stt.timeout",
        label="请求超时（秒）",
        type=SettingType.FLOAT,
        default=60.0,
        group="STT",
        section="请求限制",
        order=200,
        scope="server",
    ),
    SettingsSpec(
        key="stt.max_attempts",
        label="请求尝试上限（次）",
        type=SettingType.INT,
        default=DEFAULT_MAX_ATTEMPTS,
        group="STT",
        section="请求限制",
        order=210,
        scope="server",
    ),
    SettingsSpec(
        key="stt.tencent.poll_interval",
        label="腾讯云任务轮询间隔（秒）",
        type=SettingType.FLOAT,
        default=TENCENT_DEFAULT_POLL_INTERVAL,
        group="STT",
        section="请求限制",
        order=220,
        visible_when=("stt.provider", ("tencent_asr",)),
        scope="server",
    ),
]


class STTService:
    def __init__(self, plugin: STTPlugin) -> None:
        self._plugin = plugin

    def enabled(self) -> bool:
        return self._plugin.enabled()

    def is_byok(self) -> bool:
        return self._plugin.is_byok()

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.run_stt_chunk(ctx, start, end)

    def run_stt_live(self, ctx: StepContext) -> None:
        self._plugin.run_stt_live(ctx)

    def get_feed(self, class_id: str) -> dict[str, Any]:
        return self._plugin.get_feed(class_id)


class STTPlugin(Plugin):
    id = "stt"
    permissions = (
        PermissionSpec("stt.transcript.read", "查看语音转写", Decision.ALLOW),
    )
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

    def _route(self) -> tuple[str, str]:
        if not self._setting("stt.use_personal"):
            return "compatible", ""
        name = self._setting("stt.provider")
        return name, self._setting(
            "stt.api_key"
        ).strip() if name == "compatible" else ""

    def is_byok(self) -> bool:
        return self._route() != ("compatible", "")

    def _quota(self) -> Any:
        return self._ctx.service("quota")

    def _register_settings(self) -> None:
        settings = self._ctx.require("settings")
        for spec in _SETTING_SPECS:
            settings.register(spec)

    @contextmanager
    def _provider(self, ctx: StepContext, route: tuple[str, str]):
        name, api_key = route
        provider = providers.create_provider(
            name,
            get=lambda key: api_key if key == "stt.api_key" else self._setting(key),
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
        with self._provider(ctx, self._route()) as provider:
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
            if ctx.is_cancelled():
                return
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

        @user_context(ctx.user_id)
        def receive():
            nonlocal last_activity
            try:
                while not stopped.is_set() and not ctx.is_cancelled():
                    try:
                        event = stream.receive(timeout=0.1)
                    except TimeoutError:
                        continue
                    if stopped.is_set() or ctx.is_cancelled():
                        return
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
                        if not start <= processed <= state["sent"] + 0.002:
                            raise STTError("Invalid STT progress.")
                        if progress is not None:
                            progress(min(processed, state["sent"]))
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
            except Exception as exc:
                logging.getLogger(__name__).exception("STT receiver failed")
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
            try:
                provider.close_stream(stream)
            finally:
                if receiver is not None and receiver.ident is not None:
                    receiver.join()

    def _write_status(
        self, ctx: StepContext, *, degraded: bool, reason: str = ""
    ) -> None:
        if ctx.workspace is None:
            return
        status_path = ctx.workspace.path(f"stt/{ctx.step_id}.status.json")
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(
            json.dumps(
                {"degraded": degraded, "reason": reason},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        if ctx.is_cancelled():
            return
        duration = max(0.0, end - start)
        quota = self._quota()
        route = self._route()
        byok = route != ("compatible", "")

        ctx.report_progress(0, duration, "seconds")
        if quota is not None and not quota.check_stt_available(
            user_id=ctx.user_id, is_byok=byok, min_seconds=1
        ):
            # Pure-visual degradation: skip STT cleanly without failing the phase
            self._write_status(ctx, degraded=True, reason="stt_quota_exhausted")
            self._write(ctx, f"stt/{ctx.step_id}.jsonl", [])
            ctx.report_progress(duration, duration, "seconds")
            return

        pcm_path = ctx.workspace.path(f"audio/{ctx.step_id}.pcm")
        if not pcm_path.is_file() or pcm_path.stat().st_size == 0:
            self._write_status(ctx, degraded=True, reason="no_audio_stream")
            self._write(ctx, f"stt/{ctx.step_id}.jsonl", [])
            ctx.report_progress(duration, duration, "seconds")
            return

        def progress(processed):
            ctx.report_progress(processed - start, duration, "seconds")

        def blocks():
            with ctx.workspace.path(f"audio/{ctx.step_id}.pcm").open("rb") as source:
                while not ctx.is_cancelled() and (block := source.read(65536)):
                    yield block

        records: list[dict[str, Any]] = []
        succeeded = False
        try:
            with closing(blocks()) as audio, self._provider(ctx, route) as provider:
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
            if not ctx.is_cancelled():
                succeeded = True
        except (RuntimeError, OSError, WebSocketException) as exc:
            if ctx.is_cancelled():
                return
            ctx.report_outcome(StepOutcome.SKIP, reason="provider_error")
            records.clear()
            self._ctx.logger.warning("STT step %s failed: %s", ctx.step_id, exc)
            self._ctx.events.emit(
                "toast",
                user_id=ctx.user_id,
                level="error",
                message=f"{ctx.step_id}：{exc}",
            )
            ctx.report_progress(duration, duration, "seconds")

        if ctx.is_cancelled():
            return
        if succeeded and quota is not None and duration > 0:
            quota.charge_stt_seconds(
                min(duration, pcm_path.stat().st_size / 32000),
                user_id=ctx.user_id,
                is_byok=byok,
                ref_key=f"{ctx.class_id}:{ctx.step_id}",
            )
        self._write_status(
            ctx, degraded=not succeeded, reason="" if succeeded else "stt_unavailable"
        )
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
            self._ctx.events.emit(
                "stt.updated", user_id=ctx.user_id, class_id=ctx.class_id
            )

    def run_stt_live(self, ctx: StepContext) -> None:
        ctx.workspace.path("transcript.jsonl").write_text("", encoding="utf-8")
        channel = ctx.channel.channel("audio", maxsize=2)
        quota = self._quota()
        route = self._route()
        byok = route != ("compatible", "")
        end = 0.0
        billed = 0.0
        processed_seconds = 0.0
        received = 0.0
        reported = 0.0
        progress_lock = threading.Lock()
        ctx.report_progress(0, 0, "seconds")

        if quota is not None and not quota.check_stt_available(
            user_id=ctx.user_id, is_byok=byok, min_seconds=1
        ):
            # Drain live audio channel so media producer & VLM live stream never block
            while not ctx.is_cancelled():
                item = channel.get(ctx.cancel_event)
                if item is EOF:
                    break
                received += len(item["pcm"]) / 32000
            if not ctx.is_cancelled():
                ctx.workspace.commit(("transcript.jsonl",))
                self._ctx.events.emit(
                    "stt.updated",
                    user_id=ctx.user_id,
                    class_id=ctx.class_id,
                    end=0.0,
                    final=True,
                )
            return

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

        def progress(processed, *, skipped=False):
            nonlocal end, billed, processed_seconds
            delta_to_bill = 0.0
            with progress_lock:
                if processed > end:
                    if not skipped:
                        processed_seconds += processed - end
                        delta_to_bill = processed_seconds - billed
                    end = processed
                ctx.report_progress(end, received, "seconds")
            if quota is not None and delta_to_bill >= 1.0:
                whole_seconds = int(delta_to_bill)
                quota.charge_stt_seconds(
                    whole_seconds,
                    user_id=ctx.user_id,
                    is_byok=byok,
                    ref_key=f"{ctx.class_id}:live",
                )
                with progress_lock:
                    # A later credit grant must not pay for earlier audio.
                    billed += whole_seconds
            ctx.workspace.commit(("transcript.jsonl",))
            self._ctx.events.emit(
                "stt.updated",
                user_id=ctx.user_id,
                class_id=ctx.class_id,
                end=end,
                final=False,
            )

        def publish(records, *, end=None):
            self._write(ctx, "transcript.jsonl", records, notify=False)
            if end is not None:
                progress(end)

        audio = blocks()
        while not ctx.is_cancelled():
            offset = received
            try:
                with self._provider(ctx, route) as provider:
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
                ctx.report_outcome(StepOutcome.SKIP, reason="provider_error")
                self._ctx.logger.warning("STT live stream failed: %s", exc)
                self._ctx.events.emit(
                    "toast",
                    user_id=ctx.user_id,
                    level="error",
                    message=f"{ctx.step_id}：{exc}",
                )
                if received == offset and next(audio, None) is None:
                    break
                progress(received, skipped=True)
        if not ctx.is_cancelled():
            if quota is not None and processed_seconds > billed:
                quota.charge_stt_seconds(
                    processed_seconds - billed,
                    user_id=ctx.user_id,
                    is_byok=byok,
                    ref_key=f"{ctx.class_id}:live_tail",
                )
            ctx.workspace.commit(("transcript.jsonl",))
            self._ctx.events.emit(
                "stt.updated",
                user_id=ctx.user_id,
                class_id=ctx.class_id,
                end=end,
                final=True,
            )

    def get_feed(self, class_id: str) -> dict[str, Any]:
        workspace = PhaseWorkspace(self._ctx.data_dir, class_id, "prepare")
        transcript = workspace.resolve("transcript.jsonl")
        records = read_log(transcript)
        if not transcript.is_file():
            for name in workspace.list_files():
                if name.startswith("stt/") and name.endswith(".jsonl"):
                    records.extend(read_log(workspace.resolve(name)))
        records.sort(key=lambda item: float(item.get("start") or 0))
        return {"class_id": class_id, "entries": records, "items": records}


__all__ = ["STTPlugin"]
