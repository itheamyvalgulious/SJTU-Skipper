"""Tencent Cloud Recording File Recognition (ASR) BYOK adapter.

Implements Tencent Cloud API v3 **TC3-HMAC-SHA256** request signing against
``asr.tencentcloudapi.com`` (version ``2019-06-14``):

1. ``CreateRecTask`` uploads the WAV payload inline (``SourceType=1``,
   ``ChannelNum=1``, ``ResTextFormat=2``) and obtains ``Response.Data.TaskId``.
2. ``DescribeTaskStatus`` polls task completion with cancellation and timeout
   enforcement, preferring ``ResultDetail`` sentence timestamps and falling back
   to ``[mm:ss.xxx,mm:ss.xxx] text`` lines in ``Result``.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
import hashlib
import hmac
import io
import json
import re
import threading
import time
import wave
from collections.abc import Callable
from typing import Any, Self
from urllib.parse import urlsplit

import httpx2

from .client import (
    CANCELLED,
    DEFAULT_MAX_ATTEMPTS,
    attempt_limit,
    retry_delay,
    retryable,
    temporary_http_failure,
)
from .errors import STTError

API_SERVICE = "asr"
API_VERSION = "2019-06-14"
SIGN_ALGORITHM = "TC3-HMAC-SHA256"
CONTENT_TYPE = "application/json; charset=utf-8"

DEFAULT_ENGINE_MODEL_TYPE = "16k_zh"
DEFAULT_ENDPOINT = "https://asr.tencentcloudapi.com"
DEFAULT_POLL_INTERVAL = 0.5
MAX_WINDOW_SECONDS = 300.0

ENGINE_MODEL_OPTIONS: tuple[tuple[str, str], ...] = (
    (DEFAULT_ENGINE_MODEL_TYPE, "16k_zh（中文普通话通用，推荐）"),
    ("16k_zh_large", "16k_zh_large（普方英大模型）"),
    ("16k_zh-PY", "16k_zh-PY（中英粤混合）"),
    ("16k_en", "16k_en（英语）"),
    ("16k_ja", "16k_ja（日语）"),
    ("16k_ko", "16k_ko（韩语）"),
)

Settings = Callable[[str], Any]

_RESULT_LINE_RE = re.compile(
    r"^\s*\[\s*"
    r"(?P<start>\d+:\d{1,2}(?:\.\d+)?(?::\d{1,2}(?:\.\d+)?)?)"
    r"\s*,\s*"
    r"(?P<end>\d+:\d{1,2}(?:\.\d+)?(?::\d{1,2}(?:\.\d+)?)?)"
    r"(?:\s*,\s*[^\]]*)?"
    r"\s*\]\s*(?P<text>.*?)\s*$"
)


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


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def build_tc3_headers(
    *,
    secret_id: str,
    secret_key: str,
    action: str,
    payload_bytes: bytes,
    endpoint: str = DEFAULT_ENDPOINT,
    timestamp: int | None = None,
    service: str = API_SERVICE,
    version: str = API_VERSION,
) -> dict[str, str]:
    """Construct Tencent Cloud API v3 ``TC3-HMAC-SHA256`` signed HTTP headers."""

    ts = int(time.time()) if timestamp is None else int(timestamp)
    date = datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d")

    parts = urlsplit(endpoint)
    host = (parts.netloc or "asr.tencentcloudapi.com").strip().lower()
    canonical_uri = parts.path or "/"
    canonical_querystring = parts.query or ""

    signed_headers = "content-type;host;x-tc-action"
    canonical_headers = (
        f"content-type:{CONTENT_TYPE}\n"
        f"host:{host}\n"
        f"x-tc-action:{action.lower()}\n"
    )
    hashed_request_payload = hashlib.sha256(payload_bytes).hexdigest().lower()
    canonical_request = (
        f"POST\n"
        f"{canonical_uri}\n"
        f"{canonical_querystring}\n"
        f"{canonical_headers}\n"
        f"{signed_headers}\n"
        f"{hashed_request_payload}"
    )

    credential_scope = f"{date}/{service}/tc3_request"
    hashed_canonical_request = (
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest().lower()
    )
    string_to_sign = (
        f"{SIGN_ALGORITHM}\n"
        f"{ts}\n"
        f"{credential_scope}\n"
        f"{hashed_canonical_request}"
    )

    secret_date = _hmac_sha256(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = _hmac_sha256(secret_date, service)
    secret_signing = _hmac_sha256(secret_service, "tc3_request")
    signature = (
        hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256)
        .hexdigest()
        .lower()
    )

    authorization = (
        f"{SIGN_ALGORITHM} "
        f"Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, "
        f"Signature={signature}"
    )
    return {
        "Authorization": authorization,
        "Content-Type": CONTENT_TYPE,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Version": version,
        "X-TC-Timestamp": str(ts),
    }


def _parse_timestamp_ms(token: str) -> float:
    parts = token.strip().split(":")
    if len(parts) == 2:
        minutes = int(parts[0])
        seconds = float(parts[1])
        return round((minutes * 60.0 + seconds) * 1000.0, 3)
    if len(parts) == 3:
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = float(parts[2])
        return round((hours * 3600.0 + minutes * 60.0 + seconds) * 1000.0, 3)
    raise ValueError(f"Invalid Tencent ASR timestamp: {token!r}")


def parse_result_text(
    result_text: str,
    *,
    duration_ms: float,
) -> list[tuple[float, float, str]]:
    """Parse ``[mm:ss.xxx,mm:ss.xxx] text`` fallback lines from Tencent ``Result``."""

    text = str(result_text or "")
    if not text.strip():
        return []
    parsed: list[tuple[float, float, str]] = []
    matched_any = False
    for line in text.splitlines():
        if not line.strip():
            continue
        match = _RESULT_LINE_RE.match(line)
        if match is None:
            continue
        matched_any = True
        start_ms = _parse_timestamp_ms(match.group("start"))
        end_ms = _parse_timestamp_ms(match.group("end"))
        sentence = match.group("text").strip()
        if sentence:
            parsed.append((start_ms, end_ms, sentence))
    if not matched_any:
        cleaned = text.strip()
        if cleaned:
            parsed.append((0.0, duration_ms, cleaned))
    return parsed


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


class TencentASRProvider:
    """Adapter between the STT core and Tencent Cloud Recording File Recognition."""

    name = "tencent_asr"
    label = "腾讯云录音文件识别（自有 API）"
    supports_stream = False
    max_window = MAX_WINDOW_SECONDS

    def __init__(
        self,
        get: Settings,
        *,
        timeout: float = 60.0,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._get = get
        self._timeout = max(0.05, float(timeout))
        self._clock = clock
        self._cancel = threading.Event()
        self._http = httpx2.Client(timeout=self._timeout, transport=transport)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Provider protocol
    # ------------------------------------------------------------------
    @staticmethod
    def configured(get: Settings) -> bool:
        secret_id = str(get("stt.tencent.secret_id") or "").strip()
        secret_key = str(get("stt.tencent.secret_key") or "").strip()
        return bool(secret_id and secret_key)

    @classmethod
    def describe(cls, get: Settings) -> dict[str, Any]:
        endpoint = (
            str(get("stt.tencent.endpoint") or "").strip() or DEFAULT_ENDPOINT
        )
        model = (
            str(get("stt.tencent.engine_model_type") or "").strip()
            or DEFAULT_ENGINE_MODEL_TYPE
        )
        language = str(get("stt.language") or "").strip() or "Chinese"
        return {
            "endpoint": endpoint,
            "model": model,
            "language": language,
            "missing": (
                "腾讯云凭据未配置：请填写 stt.tencent.secret_id 与 "
                "stt.tencent.secret_key"
            ),
        }

    @classmethod
    def create(
        cls,
        get: Settings,
        *,
        timeout: float = 60.0,
        transport: Any = None,
    ) -> TencentASRProvider:
        return cls(get, timeout=timeout, transport=transport)

    def metadata(self, context: str = "") -> dict[str, str]:
        language = str(self._get("stt.language") or "").strip() or "Chinese"
        return {"language": language, "context": context}

    def transcribe(self, wav: bytes, *, language: str, context: str) -> dict[str, Any]:
        del context
        duration_ms, _framerate = inspect_wav(wav)
        secret_id = str(self._get("stt.tencent.secret_id") or "").strip()
        secret_key = str(self._get("stt.tencent.secret_key") or "").strip()
        if not secret_id or not secret_key:
            raise STTError(
                "腾讯云凭据未配置：请填写 stt.tencent.secret_id 与 "
                "stt.tencent.secret_key"
            )

        engine_model_type = (
            str(self._get("stt.tencent.engine_model_type") or "").strip()
            or DEFAULT_ENGINE_MODEL_TYPE
        )
        endpoint = (
            str(self._get("stt.tencent.endpoint") or "").strip() or DEFAULT_ENDPOINT
        )
        poll_interval = self._poll_interval()
        max_attempts = _max_attempts(self._get)

        deadline = time.monotonic() + self._timeout

        create_payload = {
            "EngineModelType": engine_model_type,
            "ChannelNum": 1,
            "ResTextFormat": 2,
            "SourceType": 1,
            "Data": base64.b64encode(wav).decode("ascii"),
            "DataLen": len(wav),
        }
        create_resp = self._request_with_retry(
            action="CreateRecTask",
            payload=create_payload,
            secret_id=secret_id,
            secret_key=secret_key,
            endpoint=endpoint,
            max_attempts=max_attempts,
        )
        create_data = create_resp.get("Data")
        if not isinstance(create_data, dict) or create_data.get("TaskId") is None:
            raise STTError("腾讯云 CreateRecTask 未返回有效的 TaskId")
        task_id = int(create_data["TaskId"])

        while True:
            if self._cancel.is_set():
                raise STTError(CANCELLED)
            if time.monotonic() >= deadline:
                raise STTError(
                    f"腾讯云录音识别轮询超时（TaskId={task_id}，"
                    f"timeout={self._timeout}s）"
                )

            status_resp = self._request_with_retry(
                action="DescribeTaskStatus",
                payload={"TaskId": task_id},
                secret_id=secret_id,
                secret_key=secret_key,
                endpoint=endpoint,
                max_attempts=max_attempts,
            )
            data = status_resp.get("Data")
            if not isinstance(data, dict):
                raise STTError("腾讯云 DescribeTaskStatus 返回的数据格式无效")

            status = data.get("Status")
            if status in (0, 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise STTError(
                        f"腾讯云录音识别轮询超时（TaskId={task_id}，"
                        f"timeout={self._timeout}s）"
                    )
                wait_seconds = min(poll_interval, remaining)
                if self._cancel.wait(wait_seconds):
                    raise STTError(CANCELLED)
                continue

            if status == 3:
                error_msg = str(
                    data.get("ErrorMsg") or "腾讯云录音文件识别任务失败"
                ).strip()
                raise STTError(error_msg)

            if status == 2:
                raw_segments = _extract_tencent_segments(
                    data, duration_ms=duration_ms
                )
                return {
                    "duration_ms": duration_ms,
                    "model": engine_model_type,
                    "language": language,
                    "segments": _clamp_segments(raw_segments, duration_ms),
                }

            raise STTError(f"腾讯云 DescribeTaskStatus 返回未知状态：{status!r}")

    def cancel(self) -> None:
        self._cancel.set()

    def close(self) -> None:
        self.cancel()
        self._http.close()

    # ------------------------------------------------------------------
    # Signed API transport
    # ------------------------------------------------------------------
    def _poll_interval(self) -> float:
        raw = self._get("stt.tencent.poll_interval")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return DEFAULT_POLL_INTERVAL
        return max(0.0, float(raw))

    def _request_with_retry(
        self,
        *,
        action: str,
        payload: dict[str, Any],
        secret_id: str,
        secret_key: str,
        endpoint: str,
        max_attempts: int,
    ) -> dict[str, Any]:
        attempt = 1
        while True:
            if self._cancel.is_set():
                raise STTError(CANCELLED)
            try:
                return self._post_signed(
                    action=action,
                    payload=payload,
                    secret_id=secret_id,
                    secret_key=secret_key,
                    endpoint=endpoint,
                )
            except STTError as exc:
                if self._cancel.is_set():
                    raise STTError(CANCELLED) from exc
                if attempt >= max_attempts or not retryable(exc):
                    raise
                if self._cancel.wait(retry_delay(attempt)):
                    raise STTError(CANCELLED) from exc
                attempt += 1

    def _post_signed(
        self,
        *,
        action: str,
        payload: dict[str, Any],
        secret_id: str,
        secret_key: str,
        endpoint: str,
    ) -> dict[str, Any]:
        payload_bytes = json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        headers = build_tc3_headers(
            secret_id=secret_id,
            secret_key=secret_key,
            action=action,
            payload_bytes=payload_bytes,
            endpoint=endpoint,
            timestamp=int(self._clock()),
        )
        url = endpoint if urlsplit(endpoint).path else f"{endpoint.rstrip('/')}/"
        try:
            response = self._http.post(url, content=payload_bytes, headers=headers)
        except httpx2.HTTPError as exc:
            raise STTError(
                f"请求腾讯云 ASR（{action}）失败：{exc}",
                connection_failed=temporary_http_failure(exc),
            ) from exc

        if not response.is_success:
            raise STTError(
                f"腾讯云 ASR（{action}）HTTP {response.status_code}："
                f"{response.text.strip() or '未知错误'}",
                status_code=response.status_code,
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise STTError(
                f"腾讯云 ASR（{action}）返回了非 JSON 响应"
                f"（HTTP {response.status_code}）"
            ) from exc

        resp = body.get("Response") if isinstance(body, dict) else None
        if not isinstance(resp, dict):
            raise STTError(f"腾讯云 ASR（{action}）响应缺少 Response 字段")

        error = resp.get("Error")
        if isinstance(error, dict) and (error.get("Code") or error.get("Message")):
            code = str(error.get("Code") or "").strip()
            msg = str(error.get("Message") or code or "未知错误").strip()
            detail = (
                f"腾讯云 ASR {action} 错误（{code}）：{msg}" if code else msg
            )
            raise STTError(detail)

        return resp


def _extract_tencent_segments(
    data: dict[str, Any],
    *,
    duration_ms: float,
) -> list[tuple[Any, Any, Any]]:
    detail = data.get("ResultDetail")
    if isinstance(detail, list) and detail:
        extracted: list[tuple[Any, Any, Any]] = []
        for item in detail:
            if not isinstance(item, dict):
                continue
            start_ms = item.get("StartMs")
            end_ms = item.get("EndMs")
            text = item.get("FinalSentence")
            if text is None:
                text = item.get("SliceSentence")
            extracted.append((start_ms, end_ms, text))
        return extracted

    result_text = str(data.get("Result") or "")
    return parse_result_text(result_text, duration_ms=duration_ms)


__all__ = [
    "API_SERVICE",
    "API_VERSION",
    "CONTENT_TYPE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_ENGINE_MODEL_TYPE",
    "DEFAULT_POLL_INTERVAL",
    "ENGINE_MODEL_OPTIONS",
    "MAX_WINDOW_SECONDS",
    "SIGN_ALGORITHM",
    "TencentASRProvider",
    "build_tc3_headers",
    "inspect_wav",
    "parse_result_text",
]
