from __future__ import annotations

import errno
import json
import socket
import threading
from collections.abc import Sequence
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx2
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidStatus
from websockets.sync.client import connect

from .errors import STTError


class STTEventType(StrEnum):
    START = "start"
    FINISH = "finish"
    RESET = "reset"
    READY = "ready"
    ACCEPTED = "accepted"
    PARTIAL = "partial"
    ANOMALY = "anomaly"
    FINAL = "final"
    PROGRESS = "progress"
    DONE = "done"
    ERROR = "error"


RETRY_STATUSES = frozenset((429, 502, 503, 504))
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_SERVER_URL = "http://127.0.0.1:8766"
CANCELLED = "The STT request was cancelled."
_TEMPORARY_ERRNOS = frozenset(
    (
        errno.ECONNABORTED,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ENETRESET,
        errno.ENETUNREACH,
        errno.EPIPE,
        errno.ETIMEDOUT,
    )
)
_RETRY_CLOSE_CODES = frozenset((1000, 1001, 1005, 1011, 1012, 1013, 1014))


def attempt_limit(get: Any) -> int:
    return max(1, int(get("stt.max_attempts")))


def retry_delay(failed_attempt: int) -> float:
    return 0.25 * 2 ** min(failed_attempt - 1, 5)


def retryable(error: BaseException) -> bool:
    return isinstance(error, STTError) and (
        error.status_code in RETRY_STATUSES or error.connection_failed
    )


def _temporary_socket_failure(error: OSError) -> bool:
    if isinstance(error, socket.gaierror):
        return error.errno == socket.EAI_AGAIN
    return (
        isinstance(error, (ConnectionError, TimeoutError))
        or error.errno in _TEMPORARY_ERRNOS
    )


def temporary_http_failure(error: httpx2.HTTPError) -> bool:
    if isinstance(
        error,
        (
            httpx2.ConnectTimeout,
            httpx2.ReadTimeout,
            httpx2.WriteTimeout,
            httpx2.ReadError,
            httpx2.WriteError,
        ),
    ):
        return True
    if isinstance(error, httpx2.ConnectError):
        cause = error.__cause__
        while cause is not None:
            if isinstance(cause, OSError):
                return _temporary_socket_failure(cause)
            cause = cause.__cause__
        return True
    if isinstance(error, httpx2.RemoteProtocolError):
        # HTTPX uses this type for both clean EOF and invalid HTTP.
        message = str(error)
        return message in (
            "Server disconnected",
            "Server disconnected without sending a response.",
        ) or message.startswith(
            "peer closed connection without sending complete message body "
        )
    return False


def _temporary_stream_failure(error: ConnectionClosed | OSError) -> bool:
    if isinstance(error, ConnectionClosed):
        return all(
            frame is None or frame.code in _RETRY_CLOSE_CODES
            for frame in (error.rcvd, error.sent)
        )
    return _temporary_socket_failure(error)


class STTStream:
    """Send PCM independently of the single event receiver."""

    def __init__(self, socket: Any) -> None:
        self._socket = socket
        self.metadata: dict[str, Any] = {}

    def send(self, pcm: bytes) -> None:
        if len(pcm) > 6400:
            raise STTError("PCM frames must not exceed 6400 bytes.")
        try:
            self._socket.send(pcm)
        except (ConnectionClosed, OSError) as exc:
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc

    def receive(self, timeout: float | None = None) -> dict[str, Any]:
        try:
            raw = self._socket.recv(timeout=timeout)
        except TimeoutError:
            raise
        except (ConnectionClosed, OSError) as exc:
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc
        try:
            event = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise STTError("The STT service returned an invalid event.") from exc
        if not isinstance(event, dict) or "type" not in event:
            raise STTError("The STT service returned an invalid event.")
        if event["type"] == STTEventType.ERROR:
            code = event.get("code")
            status = {
                "overloaded": 429,
                "backend": 502,
                "backend_failed": 502,
                "backend_failure": 502,
            }.get(code)
            raise STTError(str(event.get("message", code)), status_code=status)
        try:
            event["type"] = STTEventType(event["type"])
        except ValueError as exc:
            raise STTError("The STT service returned an invalid event type.") from exc
        return event

    def finish(self) -> None:
        self._control({"type": STTEventType.FINISH})

    def reset(self, offset_ms: int) -> None:
        self._control({"type": STTEventType.RESET, "offset_ms": offset_ms})

    def _control(self, event: dict[str, Any]) -> None:
        try:
            self._socket.send(json.dumps(event))
        except (ConnectionClosed, OSError) as exc:
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc

    def close(self) -> None:
        self._socket.close()


class STTClient:
    """Compatible HTTP/WebSocket STT service adapter with custom base_url & API Key support.

    Reuse one HTTP pool for concurrent uploads and track active streams.
    """

    name = "compatible"
    label = "默认 STT（Qwen3-ASR-1.7B，无需配置）"
    supports_stream = True
    max_window = 120.0

    def __init__(
        self,
        server_url: str,
        *,
        api_key: str = "",
        timeout: float = 60.0,
        language: str = "Chinese",
        context: str = "",
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self.server_url = server_url.strip().rstrip("/")
        self.api_key = str(api_key or "").strip()
        self.timeout = timeout
        self._language = language
        self._context = context
        self._max_attempts = max_attempts
        self._http = httpx2.Client(
            timeout=timeout,
            transport=transport,
            headers=self.auth_headers(),
        )
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._streams: set[STTStream] = set()

    def auth_headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {
            "Authorization": f"Bearer {self.api_key}",
            "X-API-Key": self.api_key,
        }

    @staticmethod
    def configured(get: Any) -> bool:
        return bool(str(get("stt.server_url") or "").strip())

    @classmethod
    def describe(cls, get: Any) -> dict[str, Any]:
        return {
            "endpoint": str(get("stt.server_url") or ""),
            "model": "",
            "language": str(get("stt.language") or ""),
            "has_api_key": bool(str(get("stt.api_key") or "").strip()),
            "missing": "兼容 STT 服务地址为空",
        }

    @classmethod
    def create(
        cls, get: Any, *, timeout: float = 60.0, transport: Any = None
    ) -> STTClient:
        return cls(
            str(get("stt.server_url") or ""),
            api_key=str(get("stt.api_key") or ""),
            timeout=timeout,
            language=str(get("stt.language")),
            max_attempts=attempt_limit(get),
            transport=transport,
        )

    def metadata(self, context: str = "") -> dict[str, str]:
        return {"language": self._language, "context": context}

    def transcribe(self, wav: bytes, *, language: str, context: str) -> dict[str, Any]:
        files = [
            (
                "metadata",
                (
                    None,
                    json.dumps({"language": language, "context": context}),
                    "application/json",
                ),
            ),
            ("audio", ("audio.wav", wav, "audio/wav")),
        ]
        attempt = 1
        while True:
            if self._cancel.is_set():
                raise STTError(CANCELLED)
            try:
                return self._post(files)
            except STTError as exc:
                if attempt >= self._max_attempts or not retryable(exc):
                    raise
                if self._cancel.wait(retry_delay(attempt)):
                    raise STTError(CANCELLED) from exc
                attempt += 1

    def _post(
        self, files: Sequence[tuple[str, tuple[str | None, str | bytes, str]]]
    ) -> dict[str, Any]:
        try:
            response = self._http.post(
                self.server_url + "/v1/transcriptions",
                files=files,
                headers=self.auth_headers(),
            )
        except httpx2.HTTPError as exc:
            raise STTError(
                str(exc), connection_failed=temporary_http_failure(exc)
            ) from exc
        if not response.is_success:
            try:
                message = response.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = response.text
            raise STTError(str(message), status_code=response.status_code)
        try:
            result = response.json()
            if not isinstance(result, dict) or not isinstance(result["segments"], list):
                raise TypeError
            return result
        except (ValueError, KeyError, TypeError) as exc:
            raise STTError(
                "The STT service returned an invalid transcription."
            ) from exc

    def stream(
        self, *, language: str, context: str, concurrency: int, offline: bool
    ) -> STTStream:
        if self._cancel.is_set():
            raise STTError(CANCELLED)
        parts = urlsplit(self.server_url)
        url = urlunsplit(
            (
                "wss" if parts.scheme == "https" else "ws",
                parts.netloc,
                parts.path + "/v1/stream",
                "mode=" + ("offline" if offline else "live"),
                "",
            )
        )
        headers = self.auth_headers()
        connect_kwargs: dict[str, Any] = {
            "open_timeout": self.timeout,
            "close_timeout": 1,
            "max_size": 1024 * 1024,
            "max_queue": 16,
        }
        if headers:
            connect_kwargs["additional_headers"] = headers
        try:
            socket = connect(url, **connect_kwargs)
        except InvalidStatus as exc:
            raise STTError(str(exc), status_code=exc.response.status_code) from exc
        except InvalidMessage as exc:
            raise STTError(
                str(exc), connection_failed=isinstance(exc.__cause__, EOFError)
            ) from exc
        except (ConnectionClosed, OSError) as exc:
            raise STTError(
                str(exc), connection_failed=_temporary_stream_failure(exc)
            ) from exc
        stream = STTStream(socket)
        with self._lock:
            if self._cancel.is_set():
                stream.close()
                raise STTError(CANCELLED)
            self._streams.add(stream)
        try:
            stream._control(
                {
                    "type": STTEventType.START,
                    "language": language,
                    "context": context,
                    "mode": "offline" if offline else "live",
                    "concurrency": concurrency,
                }
            )
            try:
                stream.metadata = stream.receive(self.timeout)
            except TimeoutError as exc:
                raise STTError(
                    "The STT service did not send the ready event.",
                    connection_failed=True,
                ) from exc
            if stream.metadata.get("type") != STTEventType.READY:
                raise STTError("The STT service did not accept the stream.")
        except BaseException:
            self.close_stream(stream)
            raise
        return stream

    def close_stream(self, stream: STTStream) -> None:
        with self._lock:
            self._streams.discard(stream)
        stream.close()

    def cancel(self) -> None:
        self._cancel.set()

    def close(self) -> None:
        self.cancel()
        with self._lock:
            streams = list(self._streams)
            self._streams.clear()
        for stream in streams:
            stream.close()
        self._http.close()
