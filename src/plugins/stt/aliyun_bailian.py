"""Alibaba Cloud Bailian (DashScope) Paraformer STT BYOK adapter.

Supports two transport modes configured via ``stt.aliyun.base_url``:

* **DashScope WebSocket mode** (``ws://`` or ``wss://``, default
  ``wss://dashscope.aliyuncs.com/api-ws/v1/inference``): executes the standard
  duplex ``run-task`` -> ``task-started`` -> 32 KiB binary WAV chunks ->
  ``finish-task`` -> ``result-generated`` -> ``task-finished`` lifecycle.
* **HTTP compatible gateway mode** (``http://`` or ``https://``): sends
  ``POST {base_url}/services/audio/asr/transcription`` with Bearer authentication
  and parses normalized ``segments`` or DashScope ``output.sentence`` /
  ``sentences`` payloads.
"""

from __future__ import annotations

import base64
import io
import json
import threading
import wave
from collections.abc import Callable
from typing import Any, Self
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidStatus
from websockets.sync.client import connect

from .client import (
    CANCELLED,
    DEFAULT_MAX_ATTEMPTS,
    _temporary_stream_failure,
    attempt_limit,
    retry_delay,
    retryable,
    temporary_http_failure,
)
from .errors import STTError

DEFAULT_MODEL = "paraformer-realtime-v2"
DEFAULT_BASE_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
MAX_WINDOW_SECONDS = 300.0
CHUNK_SIZE = 32 * 1024

MODEL_OPTIONS: tuple[tuple[str, str], ...] = (
    (DEFAULT_MODEL, "paraformer-realtime-v2（多语种实时识别 v2，推荐）"),
    ("paraformer-realtime-8k-v2", "paraformer-realtime-8k-v2（8kHz 实时识别 v2）"),
    ("paraformer-realtime-v1", "paraformer-realtime-v1（中文实时识别 v1）"),
)

Settings = Callable[[str], Any]

_LANGUAGE_MAP: dict[str, str] = {
    "chinese": "zh",
    "mandarin": "zh",
    "zh": "zh",
    "zh-cn": "zh",
    "zh-tw": "zh",
    "zh-hans": "zh",
    "zh-hant": "zh",
    "cmn": "zh",
    "cmn-hans-cn": "zh",
    "cantonese": "yue",
    "yue": "yue",
    "zh-hk": "yue",
    "english": "en",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "japanese": "ja",
    "ja": "ja",
    "ja-jp": "ja",
    "korean": "ko",
    "ko": "ko",
    "ko-kr": "ko",
    "german": "de",
    "de": "de",
    "french": "fr",
    "fr": "fr",
    "russian": "ru",
    "ru": "ru",
}

_RETRYABLE_ERROR_CODES: dict[str, int] = {
    "throttling": 429,
    "throttling.ratequota": 429,
    "throttling.allocationquota": 429,
    "ratelimitexceeded": 429,
    "too_many_requests": 429,
    "internalerror": 503,
    "systemerror": 503,
    "serviceunavailable": 503,
    "badgateway": 502,
    "gatewaytimeout": 504,
}


def inspect_wav(wav: bytes) -> tuple[float, int]:
    """Return ``(duration_ms, framerate)`` computed directly from WAV header."""

    try:
        with wave.open(io.BytesIO(wav), "rb") as handle:
            framerate = handle.getframerate()
            nframes = handle.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise STTError("The STT payload is not a valid WAV container.") from exc
    if framerate <= 0:
        raise STTError("The STT payload has an invalid sample rate.")
    if nframes < 0:
        raise STTError("The STT payload has an invalid frame count.")
    return (nframes / float(framerate)) * 1000.0, framerate


def _max_attempts(get: Settings) -> int:
    raw = get("stt.max_attempts")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_MAX_ATTEMPTS
    return attempt_limit(get)


def _language_hints(language: str) -> list[str]:
    text = str(language or "").strip()
    if not text:
        return ["zh"]
    hints: list[str] = []
    for token in text.replace(";", ",").split(","):
        cleaned = token.strip().lower().replace("_", "-")
        if not cleaned:
            continue
        mapped = _LANGUAGE_MAP.get(cleaned)
        if mapped is None and "-" in cleaned:
            mapped = _LANGUAGE_MAP.get(cleaned.split("-", 1)[0])
        code = mapped or cleaned
        if code not in hints:
            hints.append(code)
    return hints or ["zh"]


def _status_for_dashscope_code(code: str) -> int | None:
    lowered = code.strip().lower()
    if not lowered:
        return None
    if lowered in _RETRYABLE_ERROR_CODES:
        return _RETRYABLE_ERROR_CODES[lowered]
    if lowered.startswith("throttling"):
        return 429
    if lowered.startswith("internalerror"):
        return 503
    return None


def _clamp_segments(
    raw_segments: list[tuple[Any, Any, Any]],
    duration_ms: float,
) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for raw_start, raw_end, raw_text in raw_segments:
        text = str(raw_text or "").strip()
        if not text:
            continue
        try:
            start_val = float(raw_start) if raw_start is not None else 0.0
        except (TypeError, ValueError):
            start_val = 0.0
        try:
            end_val = float(raw_end) if raw_end is not None else duration_ms
        except (TypeError, ValueError):
            end_val = duration_ms
        start_ms = min(max(0.0, start_val), duration_ms)
        end_ms = min(max(start_ms, end_val), duration_ms)
        segments.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": text,
            }
        )
    return segments


def _extract_sentence_tuples(
    node: Any,
    *,
    require_sentence_end: bool,
) -> list[tuple[Any, Any, Any]]:
    items: list[Any]
    if isinstance(node, dict):
        items = [node]
    elif isinstance(node, list):
        items = node
    else:
        return []

    extracted: list[tuple[Any, Any, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if require_sentence_end:
            if item.get("sentence_end") is not True:
                continue
        elif "sentence_end" in item and item.get("sentence_end") is False:
            continue
        start = item.get("begin_time", item.get("start_ms"))
        end = item.get("end_time", item.get("end_ms"))
        text = item.get("text")
        extracted.append((start, end, text))
    return extracted


class AliyunParaformerProvider:
    """Adapter between the STT core and Alibaba Cloud Bailian Paraformer ASR."""

    name = "aliyun_paraformer"
    label = "阿里百炼 Paraformer（自有 API）"
    supports_stream = False
    max_window = MAX_WINDOW_SECONDS

    def __init__(
        self,
        get: Settings,
        *,
        timeout: float = 60.0,
        transport: Any = None,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self._get = get
        self._timeout = max(0.1, float(timeout))
        http_transport = (
            transport if isinstance(transport, httpx2.BaseTransport) else None
        )
        if ws_connect is not None:
            self._ws_connect: Callable[..., Any] = ws_connect
        elif callable(transport) and not isinstance(transport, httpx2.BaseTransport):
            self._ws_connect = transport
        else:
            self._ws_connect = connect
        self._http = httpx2.Client(timeout=self._timeout, transport=http_transport)
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._sockets: set[Any] = set()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Provider protocol
    # ------------------------------------------------------------------
    @staticmethod
    def configured(get: Settings) -> bool:
        return bool(str(get("stt.aliyun.api_key") or "").strip())

    @classmethod
    def describe(cls, get: Settings) -> dict[str, Any]:
        base_url = str(get("stt.aliyun.base_url") or "").strip() or DEFAULT_BASE_URL
        model = str(get("stt.aliyun.model") or "").strip() or DEFAULT_MODEL
        language = str(get("stt.language") or "").strip() or "Chinese"
        return {
            "endpoint": base_url,
            "model": model,
            "language": language,
            "missing": "阿里百炼 API Key 未配置：请填写 stt.aliyun.api_key",
        }

    @classmethod
    def create(
        cls,
        get: Settings,
        *,
        timeout: float = 60.0,
        transport: Any = None,
        ws_connect: Callable[..., Any] | None = None,
    ) -> AliyunParaformerProvider:
        return cls(
            get,
            timeout=timeout,
            transport=transport,
            ws_connect=ws_connect,
        )

    def metadata(self, context: str = "") -> dict[str, str]:
        language = str(self._get("stt.language") or "").strip() or "Chinese"
        return {"language": language, "context": context}

    def transcribe(self, wav: bytes, *, language: str, context: str) -> dict[str, Any]:
        duration_ms, framerate = inspect_wav(wav)
        api_key = str(self._get("stt.aliyun.api_key") or "").strip()
        if not api_key:
            raise STTError("阿里百炼 API Key 未配置（stt.aliyun.api_key）")
        model = str(self._get("stt.aliyun.model") or "").strip() or DEFAULT_MODEL
        base_url = (
            str(self._get("stt.aliyun.base_url") or "").strip() or DEFAULT_BASE_URL
        )
        scheme = urlsplit(base_url).scheme.lower()
        if scheme not in ("ws", "wss", "http", "https"):
            raise STTError(f"不支持的阿里百炼服务地址协议：{base_url!r}")

        max_attempts = _max_attempts(self._get)
        attempt = 1
        while True:
            if self._cancel.is_set():
                raise STTError(CANCELLED)
            try:
                if scheme in ("ws", "wss"):
                    raw_segments = self._transcribe_ws(
                        wav,
                        api_key=api_key,
                        base_url=base_url,
                        model=model,
                        framerate=framerate,
                        language=language,
                    )
                else:
                    raw_segments = self._transcribe_http(
                        wav,
                        api_key=api_key,
                        base_url=base_url,
                        model=model,
                        framerate=framerate,
                        language=language,
                        context=context,
                        duration_ms=duration_ms,
                    )
                break
            except STTError as exc:
                if self._cancel.is_set():
                    raise STTError(CANCELLED) from exc
                if attempt >= max_attempts or not retryable(exc):
                    raise
                if self._cancel.wait(retry_delay(attempt)):
                    raise STTError(CANCELLED) from exc
                attempt += 1

        return {
            "duration_ms": duration_ms,
            "model": model,
            "language": language,
            "segments": _clamp_segments(raw_segments, duration_ms),
        }

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            sockets = list(self._sockets)
            self._sockets.clear()
        for sock in sockets:
            try:
                sock.close()
            except Exception:  # noqa: BLE001 - best-effort socket teardown on cancel
                pass

    def close(self) -> None:
        self.cancel()
        self._http.close()

    # ------------------------------------------------------------------
    # DashScope WebSocket transport
    # ------------------------------------------------------------------
    def _transcribe_ws(
        self,
        wav: bytes,
        *,
        api_key: str,
        base_url: str,
        model: str,
        framerate: int,
        language: str,
    ) -> list[tuple[Any, Any, Any]]:
        try:
            socket = self._ws_connect(
                base_url,
                additional_headers={"Authorization": f"bearer {api_key}"},
                open_timeout=self._timeout,
            )
        except InvalidStatus as exc:
            raise STTError(str(exc), status_code=exc.response.status_code) from exc
        except InvalidMessage as exc:
            raise STTError(
                str(exc), connection_failed=isinstance(exc.__cause__, EOFError)
            ) from exc
        except TimeoutError as exc:
            raise STTError(str(exc), connection_failed=True) from exc
        except (ConnectionClosed, OSError) as exc:
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc

        with self._lock:
            if self._cancel.is_set():
                try:
                    socket.close()
                finally:
                    raise STTError(CANCELLED)
            self._sockets.add(socket)

        task_id = uuid4().hex
        raw_segments: list[tuple[Any, Any, Any]] = []
        try:
            run_task = {
                "header": {
                    "action": "run-task",
                    "task_id": task_id,
                    "streaming": "duplex",
                },
                "payload": {
                    "task_group": "audio",
                    "task": "asr",
                    "function": "recognition",
                    "model": model,
                    "parameters": {
                        "format": "wav",
                        "sample_rate": framerate,
                        "language_hints": _language_hints(language),
                    },
                    "input": {},
                },
            }
            self._ws_send(socket, json.dumps(run_task, ensure_ascii=False))

            while True:
                if self._cancel.is_set():
                    raise STTError(CANCELLED)
                event = self._ws_recv_json(socket)
                event_name = str((event.get("header") or {}).get("event") or "")
                if event_name == "task-started":
                    break
                if event_name == "task-failed":
                    self._raise_task_failed(event)
                raise STTError(
                    f"阿里百炼 WebSocket 未返回 task-started，收到：{event_name!r}"
                )

            for offset in range(0, len(wav), CHUNK_SIZE):
                if self._cancel.is_set():
                    raise STTError(CANCELLED)
                self._ws_send(socket, wav[offset : offset + CHUNK_SIZE])

            finish_task = {
                "header": {
                    "action": "finish-task",
                    "task_id": task_id,
                    "streaming": "duplex",
                },
                "payload": {
                    "input": {},
                },
            }
            self._ws_send(socket, json.dumps(finish_task, ensure_ascii=False))

            while True:
                if self._cancel.is_set():
                    raise STTError(CANCELLED)
                event = self._ws_recv_json(socket)
                header = event.get("header") or {}
                event_name = str(header.get("event") or "")
                payload = event.get("payload") or {}
                output = payload.get("output") if isinstance(payload, dict) else None

                if event_name == "result-generated":
                    if isinstance(output, dict):
                        sentence_node = (
                            output.get("sentence")
                            if "sentence" in output
                            else output.get("sentences")
                        )
                        raw_segments.extend(
                            _extract_sentence_tuples(
                                sentence_node, require_sentence_end=True
                            )
                        )
                elif event_name == "task-finished":
                    if isinstance(output, dict):
                        sentence_node = (
                            output.get("sentence")
                            if "sentence" in output
                            else output.get("sentences")
                        )
                        for tup in _extract_sentence_tuples(
                            sentence_node, require_sentence_end=True
                        ):
                            if not raw_segments or raw_segments[-1] != tup:
                                raw_segments.append(tup)
                    break
                elif event_name == "task-failed":
                    self._raise_task_failed(event)
                else:
                    raise STTError(
                        f"阿里百炼 WebSocket 返回未知事件：{event_name!r}"
                    )
            return raw_segments
        finally:
            with self._lock:
                self._sockets.discard(socket)
            try:
                socket.close()
            except Exception:  # noqa: BLE001 - ignore close errors during cleanup
                pass

    def _ws_send(self, socket: Any, frame: str | bytes) -> None:
        try:
            socket.send(frame)
        except TimeoutError as exc:
            raise STTError(str(exc), connection_failed=True) from exc
        except (ConnectionClosed, OSError) as exc:
            if self._cancel.is_set():
                raise STTError(CANCELLED) from exc
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc

    def _ws_recv_json(self, socket: Any) -> dict[str, Any]:
        try:
            try:
                raw = socket.recv(timeout=self._timeout)
            except TypeError:
                raw = socket.recv()
        except TimeoutError as exc:
            if self._cancel.is_set():
                raise STTError(CANCELLED) from exc
            raise STTError(
                "阿里百炼 WebSocket 响应超时", connection_failed=True
            ) from exc
        except (ConnectionClosed, OSError) as exc:
            if self._cancel.is_set():
                raise STTError(CANCELLED) from exc
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc

        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise STTError("阿里百炼 WebSocket 返回了非 UTF-8 帧") from exc
        try:
            data = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise STTError("阿里百炼 WebSocket 返回了非 JSON 事件") from exc
        if not isinstance(data, dict):
            raise STTError("阿里百炼 WebSocket 返回的事件结构无效")
        return data

    @staticmethod
    def _raise_task_failed(event: dict[str, Any]) -> None:
        header = event.get("header") or {}
        code = str(header.get("error_code") or "").strip()
        message = str(
            header.get("error_message")
            or header.get("message")
            or code
            or "未知错误"
        ).strip()
        detail = f"阿里百炼 ASR 任务失败（{code}）：{message}" if code else message
        raise STTError(detail, status_code=_status_for_dashscope_code(code))

    # ------------------------------------------------------------------
    # HTTP compatible gateway transport
    # ------------------------------------------------------------------
    def _transcribe_http(
        self,
        wav: bytes,
        *,
        api_key: str,
        base_url: str,
        model: str,
        framerate: int,
        language: str,
        context: str,
        duration_ms: float,
    ) -> list[tuple[Any, Any, Any]]:
        url = f"{base_url.rstrip('/')}/services/audio/asr/transcription"
        payload = {
            "model": model,
            "input": {
                "audio": base64.b64encode(wav).decode("ascii"),
                "format": "wav",
                "sample_rate": framerate,
            },
            "parameters": {
                "format": "wav",
                "sample_rate": framerate,
                "language_hints": _language_hints(language),
                "language": language,
                "context": context,
            },
        }
        try:
            response = self._http.post(
                url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
            )
        except httpx2.HTTPError as exc:
            raise STTError(
                f"请求阿里百炼 ASR 网关失败：{exc}",
                connection_failed=temporary_http_failure(exc),
            ) from exc

        if not response.is_success:
            message = _http_error_message(response)
            raise STTError(
                f"阿里百炼 ASR HTTP {response.status_code}：{message}",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise STTError(
                f"阿里百炼 ASR 网关返回了非 JSON 响应（HTTP {response.status_code}）"
            ) from exc
        if not isinstance(data, dict):
            raise STTError("阿里百炼 ASR 网关响应格式无效")

        return _parse_http_segments(data, duration_ms=duration_ms)


def _http_error_message(response: httpx2.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        if isinstance(data.get("error"), dict):
            msg = str(data["error"].get("message") or "").strip()
            if msg:
                return msg
        msg = str(data.get("message") or data.get("code") or "").strip()
        if msg:
            return msg
    return response.text.strip() or "未知错误"


def _parse_http_segments(
    data: dict[str, Any],
    *,
    duration_ms: float,
) -> list[tuple[Any, Any, Any]]:
    if "segments" in data:
        segments = data["segments"]
        if not isinstance(segments, list):
            raise STTError("阿里百炼 ASR 网关返回的 segments 字段不是列表")
        return _extract_sentence_tuples(segments, require_sentence_end=False)

    container = data
    if isinstance(data.get("payload"), dict):
        container = data["payload"]
    output = container.get("output") if isinstance(container, dict) else None

    if isinstance(output, dict):
        if "sentence" in output:
            return _extract_sentence_tuples(
                output["sentence"], require_sentence_end=False
            )
        if "sentences" in output:
            return _extract_sentence_tuples(
                output["sentences"], require_sentence_end=False
            )
        if isinstance(output.get("text"), str):
            text = output["text"].strip()
            return [(0.0, duration_ms, text)] if text else []

    if "sentences" in data:
        if not isinstance(data["sentences"], list):
            raise STTError("阿里百炼 ASR 网关返回的 sentences 字段不是列表")
        return _extract_sentence_tuples(
            data["sentences"], require_sentence_end=False
        )

    if data.get("code"):
        code = str(data.get("code") or "").strip()
        msg = str(data.get("message") or code).strip()
        raise STTError(
            f"阿里百炼 ASR 错误（{code}）：{msg}",
            status_code=_status_for_dashscope_code(code),
        )

    raise STTError("阿里百炼 ASR 网关响应缺少有效的 segments 或 output 结构")


__all__ = [
    "CHUNK_SIZE",
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "MAX_WINDOW_SECONDS",
    "MODEL_OPTIONS",
    "AliyunParaformerProvider",
    "inspect_wav",
]
