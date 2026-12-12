from __future__ import annotations

import base64
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import hmac
import io
import json
import threading
from typing import Any
import wave

import httpx2
import pytest

from core.scheduler import GroupChannel, StepContext
from core.scheduler.models import CancellationEvent
from plugins.stt.aliyun_bailian import (
    CHUNK_SIZE,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    AliyunParaformerProvider,
)
from plugins.stt.errors import STTError
from plugins.stt.plugin import _SETTING_SPECS, STTPlugin
from plugins.stt.tencent_cloud import (
    API_VERSION,
    DEFAULT_ENDPOINT,
    DEFAULT_ENGINE_MODEL_TYPE,
    TencentASRProvider,
    build_tc3_headers,
)
from tests.support import FakeSettings, plugin_context


def make_getter(values: dict[str, Any]):
    return FakeSettings(values, specs=_SETTING_SPECS).get


def make_wav_frames(nframes: int, *, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x01\x00" * nframes)
    return buffer.getvalue()


def make_wav(seconds: float, *, rate: int = 16000) -> bytes:
    return make_wav_frames(int(round(seconds * rate)), rate=rate)


def expected_tc3_signature(
    *,
    secret_id: str,
    secret_key: str,
    action: str,
    timestamp: int,
    host: str,
    content_type: str,
    body: bytes,
) -> tuple[str, str]:
    """Independent reference calculation of Tencent Cloud TC3-HMAC-SHA256."""

    date = datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")
    signed_headers = "content-type;host;x-tc-action"
    canonical_request = (
        "POST\n"
        "/\n"
        "\n"
        f"content-type:{content_type}\n"
        f"host:{host}\n"
        f"x-tc-action:{action.lower()}\n"
        "\n"
        f"{signed_headers}\n"
        f"{hashlib.sha256(body).hexdigest()}"
    )
    scope = f"{date}/asr/tc3_request"
    string_to_sign = (
        f"TC3-HMAC-SHA256\n"
        f"{timestamp}\n"
        f"{scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )

    def sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = sign(("TC3" + secret_key).encode("utf-8"), date)
    k_service = sign(k_date, "asr")
    k_signing = sign(k_service, "tc3_request")
    sig = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    auth = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={sig}"
    )
    return sig, auth


class FakeDashScopeSocket:
    """Deterministic duplex mock WebSocket emulating DashScope Paraformer ASR."""

    def __init__(
        self,
        *,
        on_finish_events: list[dict[str, Any]] | None = None,
        start_event: dict[str, Any] | None = None,
        block_on_recv: threading.Event | None = None,
    ) -> None:
        self.sent_frames: list[str | bytes] = []
        self.closed = False
        self._queue: deque[str] = deque()
        self._cond = threading.Condition()
        self._on_finish_events = list(on_finish_events or [])
        self._start_event = start_event
        self._block_on_recv = block_on_recv
        self.task_id: str = ""

    def send(self, frame: str | bytes) -> None:
        with self._cond:
            if self.closed:
                raise OSError("WebSocket already closed")
            self.sent_frames.append(frame)
            if isinstance(frame, str):
                msg = json.loads(frame)
                action = msg["header"]["action"]
                if action == "run-task":
                    self.task_id = msg["header"]["task_id"]
                    reply = self._start_event or {
                        "header": {
                            "task_id": self.task_id,
                            "event": "task-started",
                        },
                        "payload": {},
                    }
                    self._queue.append(json.dumps(reply, ensure_ascii=False))
                    self._cond.notify_all()
                elif action == "finish-task":
                    for event in self._on_finish_events:
                        enriched = json.loads(json.dumps(event))
                        enriched.setdefault("header", {}).setdefault(
                            "task_id", self.task_id
                        )
                        self._queue.append(json.dumps(enriched, ensure_ascii=False))
                    self._cond.notify_all()

    def recv(self, timeout: float | None = None) -> str:
        if self._block_on_recv is not None:
            self._block_on_recv.set()
        with self._cond:
            while not self._queue and not self.closed:
                if not self._cond.wait(timeout=timeout):
                    raise TimeoutError("WebSocket recv timed out")
            if self.closed and not self._queue:
                raise OSError("WebSocket closed during recv")
            return self._queue.popleft()

    def close(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()


# ===========================================================================
# 1. AliyunParaformerProvider tests
# ===========================================================================


def test_aliyun_provider_configured_describe_and_metadata() -> None:
    assert AliyunParaformerProvider.name == "aliyun_paraformer"
    assert AliyunParaformerProvider.label == "阿里百炼 Paraformer (BYOK)"
    assert AliyunParaformerProvider.supports_stream is False
    assert AliyunParaformerProvider.max_window == 300.0

    empty_get = make_getter({})
    assert AliyunParaformerProvider.configured(empty_get) is False
    assert AliyunParaformerProvider.configured(
        make_getter({"stt.aliyun.api_key": "   "})
    ) is False

    filled_get = make_getter(
        {
            "stt.aliyun.api_key": "sk-aliyun-test",
            "stt.aliyun.model": "paraformer-realtime-8k-v2",
            "stt.aliyun.base_url": "https://gateway.example.com",
            "stt.language": "English",
        }
    )
    assert AliyunParaformerProvider.configured(filled_get) is True

    default_desc = AliyunParaformerProvider.describe(empty_get)
    assert default_desc["endpoint"] == DEFAULT_BASE_URL
    assert default_desc["model"] == DEFAULT_MODEL
    assert default_desc["language"] == "Chinese"
    assert "stt.aliyun.api_key" in default_desc["missing"]

    custom_desc = AliyunParaformerProvider.describe(filled_get)
    assert custom_desc["endpoint"] == "https://gateway.example.com"
    assert custom_desc["model"] == "paraformer-realtime-8k-v2"
    assert custom_desc["language"] == "English"

    provider = AliyunParaformerProvider.create(filled_get, timeout=15.0)
    try:
        assert provider.metadata("linear algebra") == {
            "language": "English",
            "context": "linear algebra",
        }
    finally:
        provider.close()


def test_aliyun_ws_full_duplex_flow_chunking_and_clamping() -> None:
    # 5.0 seconds @ 16kHz mono 16-bit PCM -> ~160,044 bytes (> 32 KiB * 4)
    wav = make_wav(5.0, rate=16000)
    assert len(wav) > CHUNK_SIZE * 4

    connect_calls: list[dict[str, Any]] = []
    sockets: list[FakeDashScopeSocket] = []

    def fake_connect(uri: str, **kwargs: Any) -> FakeDashScopeSocket:
        connect_calls.append({"uri": uri, **kwargs})
        sock = FakeDashScopeSocket(
            on_finish_events=[
                {
                    "header": {"event": "result-generated"},
                    "payload": {
                        "output": {
                            "sentence": {
                                "begin_time": 0,
                                "end_time": 600,
                                "text": "中间态不落库",
                                "sentence_end": False,
                            }
                        }
                    },
                },
                {
                    "header": {"event": "result-generated"},
                    "payload": {
                        "output": {
                            "sentence": {
                                "begin_time": -120,
                                "end_time": 2100,
                                "text": "  第一句完整识别  ",
                                "sentence_end": True,
                            }
                        }
                    },
                },
                {
                    "header": {"event": "result-generated"},
                    "payload": {
                        "output": {
                            "sentence": {
                                "begin_time": 2300,
                                "end_time": 9999,
                                "text": "第二句超出尾部被钳制",
                                "sentence_end": True,
                            }
                        }
                    },
                },
                {
                    "header": {"event": "task-finished"},
                    "payload": {"output": {}},
                },
            ]
        )
        sockets.append(sock)
        return sock

    get = make_getter({"stt.aliyun.api_key": "sk-dashscope-key"})
    provider = AliyunParaformerProvider(get, timeout=25.0, ws_connect=fake_connect)
    try:
        result = provider.transcribe(wav, language="Chinese,English", context="physics")
    finally:
        provider.close()

    assert len(connect_calls) == 1
    assert connect_calls[0]["uri"] == DEFAULT_BASE_URL
    assert connect_calls[0]["additional_headers"] == {
        "Authorization": "bearer sk-dashscope-key"
    }
    assert connect_calls[0]["open_timeout"] == 25.0

    sock = sockets[0]
    assert sock.closed is True
    run_msg = json.loads(sock.sent_frames[0])
    finish_msg = json.loads(sock.sent_frames[-1])
    binary_chunks = sock.sent_frames[1:-1]

    assert run_msg["header"]["action"] == "run-task"
    assert run_msg["header"]["streaming"] == "duplex"
    task_id = run_msg["header"]["task_id"]
    assert len(task_id) == 32
    assert run_msg["payload"] == {
        "task_group": "audio",
        "task": "asr",
        "function": "recognition",
        "model": "paraformer-realtime-v2",
        "parameters": {
            "format": "wav",
            "sample_rate": 16000,
            "language_hints": ["zh", "en"],
        },
        "input": {},
    }

    assert all(isinstance(chunk, bytes) for chunk in binary_chunks)
    assert all(len(chunk) <= CHUNK_SIZE for chunk in binary_chunks)
    assert all(len(chunk) == CHUNK_SIZE for chunk in binary_chunks[:-1])
    assert b"".join(binary_chunks) == wav

    assert finish_msg == {
        "header": {
            "action": "finish-task",
            "task_id": task_id,
            "streaming": "duplex",
        },
        "payload": {"input": {}},
    }

    assert result == {
        "duration_ms": 5000.0,
        "model": "paraformer-realtime-v2",
        "language": "Chinese,English",
        "segments": [
            {"start_ms": 0.0, "end_ms": 2100.0, "text": "第一句完整识别"},
            {"start_ms": 2300.0, "end_ms": 5000.0, "text": "第二句超出尾部被钳制"},
        ],
    }


def test_aliyun_ws_task_failed_raises_stt_error_without_unwanted_retry() -> None:
    attempts = 0

    def fake_connect(_uri: str, **_kwargs: Any) -> FakeDashScopeSocket:
        nonlocal attempts
        attempts += 1
        return FakeDashScopeSocket(
            on_finish_events=[
                {
                    "header": {
                        "event": "task-failed",
                        "error_code": "InvalidApiKey",
                        "error_message": "Invalid API-key provided.",
                    },
                    "payload": {},
                }
            ]
        )

    provider = AliyunParaformerProvider(
        make_getter({"stt.aliyun.api_key": "bad-key", "stt.max_attempts": 4}),
        ws_connect=fake_connect,
    )
    try:
        with pytest.raises(STTError, match="InvalidApiKey"):
            provider.transcribe(make_wav(0.5), language="Chinese", context="")
    finally:
        provider.close()
    assert attempts == 1


def test_aliyun_ws_retries_transient_failures_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def fake_connect(_uri: str, **_kwargs: Any) -> FakeDashScopeSocket:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionResetError("Connection reset by peer")
        if attempts == 2:
            return FakeDashScopeSocket(
                start_event={
                    "header": {
                        "event": "task-failed",
                        "error_code": "Throttling.RateQuota",
                        "error_message": "Rate quota exceeded.",
                    }
                }
            )
        return FakeDashScopeSocket(
            on_finish_events=[
                {
                    "header": {"event": "result-generated"},
                    "payload": {
                        "output": {
                            "sentence": {
                                "begin_time": 100,
                                "end_time": 900,
                                "text": "重试成功",
                                "sentence_end": True,
                            }
                        }
                    },
                },
                {"header": {"event": "task-finished"}, "payload": {}},
            ]
        )

    provider = AliyunParaformerProvider(
        make_getter({"stt.aliyun.api_key": "sk-ok", "stt.max_attempts": 4}),
        ws_connect=fake_connect,
    )
    delays: list[float] = []
    monkeypatch.setattr(provider._cancel, "wait", lambda d: (delays.append(d), False)[1])
    try:
        result = provider.transcribe(make_wav(1.0), language="zh", context="")
    finally:
        provider.close()

    assert attempts == 3
    assert delays == [0.25, 0.5]
    assert result["segments"] == [
        {"start_ms": 100.0, "end_ms": 900.0, "text": "重试成功"}
    ]


def test_aliyun_ws_cancel_interrupts_active_recv() -> None:
    blocking = threading.Event()

    def fake_connect(_uri: str, **_kwargs: Any) -> FakeDashScopeSocket:
        # No finish events queued -> recv blocks after finish-task until closed/cancelled
        return FakeDashScopeSocket(on_finish_events=[], block_on_recv=blocking)

    provider = AliyunParaformerProvider(
        make_getter({"stt.aliyun.api_key": "sk-ok"}),
        timeout=10.0,
        ws_connect=fake_connect,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(
            provider.transcribe, make_wav(0.2), language="Chinese", context=""
        )
        assert blocking.wait(2.0)
        provider.cancel()
        with pytest.raises(STTError, match="cancelled"):
            fut.result(timeout=2.0)
    provider.close()


@pytest.mark.parametrize(
    "response_body",
    [
        {
            "segments": [
                {"start_ms": -10, "end_ms": 600, "text": "标准 segments"},
                {"start_ms": 600, "end_ms": 2000, "text": "第二段"},
            ]
        },
        {
            "output": {
                "sentence": [
                    {
                        "begin_time": -10,
                        "end_time": 600,
                        "text": "标准 segments",
                        "sentence_end": True,
                    },
                    {
                        "begin_time": 600,
                        "end_time": 2000,
                        "text": "第二段",
                        "sentence_end": True,
                    },
                ]
            }
        },
        {
            "output": {
                "sentences": [
                    {"begin_time": -10, "end_time": 600, "text": "标准 segments"},
                    {"begin_time": 600, "end_time": 2000, "text": "第二段"},
                ]
            }
        },
    ],
)
def test_aliyun_http_gateway_mode_and_exact_wav_duration(
    response_body: dict[str, Any],
) -> None:
    # Odd frame count: 19,203 frames @ 16,000 Hz -> 1200.1875 ms exact
    wav = make_wav_frames(19203, rate=16000)
    expected_duration_ms = (19203 / 16000) * 1000.0
    seen_requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_requests.append(request)
        return httpx2.Response(200, json=response_body)

    get = make_getter(
        {
            "stt.aliyun.api_key": "sk-http-gateway",
            "stt.aliyun.base_url": "https://dashscope-proxy.internal/api/v1/",
            "stt.aliyun.model": "paraformer-realtime-v2",
        }
    )
    provider = AliyunParaformerProvider.create(
        get, transport=httpx2.MockTransport(handler)
    )
    try:
        result = provider.transcribe(wav, language="Chinese", context="calculus")
    finally:
        provider.close()

    assert len(seen_requests) == 1
    req = seen_requests[0]
    assert (
        str(req.url)
        == "https://dashscope-proxy.internal/api/v1/services/audio/asr/transcription"
    )
    assert req.headers["authorization"] == "Bearer sk-http-gateway"
    sent_json = json.loads(req.content)
    assert sent_json["model"] == "paraformer-realtime-v2"
    assert base64.b64decode(sent_json["input"]["audio"]) == wav
    assert sent_json["parameters"]["sample_rate"] == 16000

    assert result["duration_ms"] == pytest.approx(expected_duration_ms, abs=1e-9)
    assert abs(float(result["duration_ms"]) / 1000.0 - (19203 / 16000)) <= 0.002
    assert result["segments"] == [
        {"start_ms": 0.0, "end_ms": 600.0, "text": "标准 segments"},
        {"start_ms": 600.0, "end_ms": expected_duration_ms, "text": "第二段"},
    ]


# ===========================================================================
# 2. TencentASRProvider tests
# ===========================================================================


def test_tencent_provider_configured_describe_and_metadata() -> None:
    assert TencentASRProvider.name == "tencent_asr"
    assert TencentASRProvider.label == "腾讯云录音文件识别 (BYOK)"
    assert TencentASRProvider.supports_stream is False
    assert TencentASRProvider.max_window == 300.0

    assert TencentASRProvider.configured(make_getter({})) is False
    assert (
        TencentASRProvider.configured(
            make_getter({"stt.tencent.secret_id": "AKID123"})
        )
        is False
    )
    assert (
        TencentASRProvider.configured(
            make_getter({"stt.tencent.secret_key": "SK123"})
        )
        is False
    )
    valid_get = make_getter(
        {
            "stt.tencent.secret_id": "AKID123",
            "stt.tencent.secret_key": "SK123",
            "stt.tencent.engine_model_type": "16k_zh_large",
            "stt.language": "Chinese",
        }
    )
    assert TencentASRProvider.configured(valid_get) is True

    desc = TencentASRProvider.describe(valid_get)
    assert desc["endpoint"] == DEFAULT_ENDPOINT
    assert desc["model"] == "16k_zh_large"
    assert desc["language"] == "Chinese"
    assert "stt.tencent.secret_id" in desc["missing"]

    default_desc = TencentASRProvider.describe(make_getter({}))
    assert default_desc["model"] == DEFAULT_ENGINE_MODEL_TYPE

    provider = TencentASRProvider.create(valid_get, timeout=30.0)
    try:
        assert provider.metadata("thermodynamics") == {
            "language": "Chinese",
            "context": "thermodynamics",
        }
    finally:
        provider.close()


def test_tencent_tc3_hmac_sha256_signature_vector() -> None:
    payload = b'{"TaskId":987654321}'
    ts = 1733918400  # 2024-12-11T12:00:00Z
    headers = build_tc3_headers(
        secret_id="tc3-example-secret-id-0001",
        secret_key="tc3-example-secret-key-0001",
        action="DescribeTaskStatus",
        payload_bytes=payload,
        endpoint="https://asr.tencentcloudapi.com",
        timestamp=ts,
    )
    expected_sig, expected_auth = expected_tc3_signature(
        secret_id="tc3-example-secret-id-0001",
        secret_key="tc3-example-secret-key-0001",
        action="DescribeTaskStatus",
        timestamp=ts,
        host="asr.tencentcloudapi.com",
        content_type="application/json; charset=utf-8",
        body=payload,
    )

    assert headers["X-TC-Action"] == "DescribeTaskStatus"
    assert headers["X-TC-Version"] == API_VERSION
    assert headers["X-TC-Timestamp"] == str(ts)
    assert headers["Host"] == "asr.tencentcloudapi.com"
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["Authorization"] == expected_auth
    assert f"Signature={expected_sig}" in headers["Authorization"]


def test_tencent_create_task_and_multi_round_polling_with_result_detail() -> None:
    wav = make_wav_frames(24005, rate=16000)  # 1500.3125 ms
    expected_duration_ms = (24005 / 16000) * 1000.0
    secret_id = "AKIDTestId"
    secret_key = "SecretKeyTestValue"
    fixed_ts = 1765450000

    actions_seen: list[str] = []
    poll_round = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal poll_round
        action = request.headers["x-tc-action"]
        actions_seen.append(action)

        # Verify TC3-HMAC-SHA256 headers on every outgoing request
        assert request.headers["x-tc-version"] == "2019-06-14"
        assert request.headers["x-tc-timestamp"] == str(fixed_ts)
        _, expected_auth = expected_tc3_signature(
            secret_id=secret_id,
            secret_key=secret_key,
            action=action,
            timestamp=fixed_ts,
            host="asr.tencentcloudapi.com",
            content_type=request.headers["content-type"],
            body=request.content,
        )
        assert request.headers["authorization"] == expected_auth

        payload = json.loads(request.content)
        if action == "CreateRecTask":
            assert payload["EngineModelType"] == "16k_zh"
            assert payload["ChannelNum"] == 1
            assert payload["ResTextFormat"] == 2
            assert payload["SourceType"] == 1
            assert payload["DataLen"] == len(wav)
            assert base64.b64decode(payload["Data"]) == wav
            return httpx2.Response(
                200,
                json={"Response": {"Data": {"TaskId": 42001}, "RequestId": "req-1"}},
            )

        assert action == "DescribeTaskStatus"
        assert payload == {"TaskId": 42001}
        poll_round += 1
        if poll_round == 1:
            return httpx2.Response(
                200,
                json={
                    "Response": {
                        "Data": {"TaskId": 42001, "Status": 0, "StatusStr": "waiting"},
                        "RequestId": "req-2",
                    }
                },
            )
        if poll_round == 2:
            return httpx2.Response(
                200,
                json={
                    "Response": {
                        "Data": {"TaskId": 42001, "Status": 1, "StatusStr": "doing"},
                        "RequestId": "req-3",
                    }
                },
            )
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Data": {
                        "TaskId": 42001,
                        "Status": 2,
                        "StatusStr": "success",
                        "Result": "[0:00.000,0:01.000] 不会被使用的回退文本",
                        "ResultDetail": [
                            {
                                "StartMs": -50,
                                "EndMs": 780,
                                "FinalSentence": "  傅里叶变换定义  ",
                            },
                            {
                                "StartMs": 800,
                                "EndMs": 2000,
                                "FinalSentence": "频域卷积定理",
                            },
                        ],
                    },
                    "RequestId": "req-4",
                }
            },
        )

    get = make_getter(
        {
            "stt.tencent.secret_id": secret_id,
            "stt.tencent.secret_key": secret_key,
            "stt.tencent.poll_interval": 0.001,
        }
    )
    provider = TencentASRProvider(
        get,
        transport=httpx2.MockTransport(handler),
        clock=lambda: float(fixed_ts),
    )
    try:
        result = provider.transcribe(wav, language="Chinese", context="")
    finally:
        provider.close()

    assert actions_seen == [
        "CreateRecTask",
        "DescribeTaskStatus",
        "DescribeTaskStatus",
        "DescribeTaskStatus",
    ]
    assert result == {
        "duration_ms": expected_duration_ms,
        "model": "16k_zh",
        "language": "Chinese",
        "segments": [
            {"start_ms": 0.0, "end_ms": 780.0, "text": "傅里叶变换定义"},
            {
                "start_ms": 800.0,
                "end_ms": expected_duration_ms,
                "text": "频域卷积定理",
            },
        ],
    }


def test_tencent_fallback_to_result_text_when_result_detail_empty() -> None:
    wav = make_wav(70.0, rate=16000)  # 70,000 ms

    def handler(request: httpx2.Request) -> httpx2.Response:
        action = request.headers["x-tc-action"]
        if action == "CreateRecTask":
            return httpx2.Response(
                200, json={"Response": {"Data": {"TaskId": 77}}}
            )
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Data": {
                        "TaskId": 77,
                        "Status": 2,
                        "ResultDetail": [],
                        "Result": (
                            "[00:00.250,00:03.500]  第一段导论 \n"
                            "[01:02.100,01:15.900] 第二段跨分钟且尾部钳制\n"
                        ),
                    }
                }
            },
        )

    provider = TencentASRProvider.create(
        make_getter(
            {
                "stt.tencent.secret_id": "id",
                "stt.tencent.secret_key": "key",
                "stt.tencent.poll_interval": 0.0,
            }
        ),
        transport=httpx2.MockTransport(handler),
    )
    try:
        result = provider.transcribe(wav, language="Chinese", context="")
    finally:
        provider.close()

    assert result["duration_ms"] == 70000.0
    assert result["segments"] == [
        {"start_ms": 250.0, "end_ms": 3500.0, "text": "第一段导论"},
        {"start_ms": 62100.0, "end_ms": 70000.0, "text": "第二段跨分钟且尾部钳制"},
    ]


def test_tencent_api_error_and_status_3_error_handling() -> None:
    # Case 1: Response.Error on CreateRecTask
    def api_error_handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": "AuthFailure.SignatureFailure",
                        "Message": "Signature validation failed.",
                    },
                    "RequestId": "err-1",
                }
            },
        )

    provider1 = TencentASRProvider.create(
        make_getter(
            {"stt.tencent.secret_id": "id", "stt.tencent.secret_key": "key"}
        ),
        transport=httpx2.MockTransport(api_error_handler),
    )
    try:
        with pytest.raises(STTError, match="AuthFailure.SignatureFailure"):
            provider1.transcribe(make_wav(0.5), language="Chinese", context="")
    finally:
        provider1.close()

    # Case 2: DescribeTaskStatus returns Status == 3 with ErrorMsg
    def task_failed_handler(request: httpx2.Request) -> httpx2.Response:
        if request.headers["x-tc-action"] == "CreateRecTask":
            return httpx2.Response(
                200, json={"Response": {"Data": {"TaskId": 99}}}
            )
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Data": {
                        "TaskId": 99,
                        "Status": 3,
                        "StatusStr": "failed",
                        "ErrorMsg": "Failed to decode corrupted audio stream.",
                    }
                }
            },
        )

    provider2 = TencentASRProvider.create(
        make_getter(
            {"stt.tencent.secret_id": "id", "stt.tencent.secret_key": "key"}
        ),
        transport=httpx2.MockTransport(task_failed_handler),
    )
    try:
        with pytest.raises(STTError, match="Failed to decode corrupted audio stream"):
            provider2.transcribe(make_wav(0.5), language="Chinese", context="")
    finally:
        provider2.close()


def test_tencent_cancel_and_timeout_interrupt_polling() -> None:
    entered_poll = threading.Event()

    def forever_running_handler(request: httpx2.Request) -> httpx2.Response:
        if request.headers["x-tc-action"] == "CreateRecTask":
            return httpx2.Response(
                200, json={"Response": {"Data": {"TaskId": 500}}}
            )
        entered_poll.set()
        return httpx2.Response(
            200,
            json={"Response": {"Data": {"TaskId": 500, "Status": 1}}},
        )

    # Test cancel() interruption during poll sleep
    provider = TencentASRProvider.create(
        make_getter(
            {
                "stt.tencent.secret_id": "id",
                "stt.tencent.secret_key": "key",
                "stt.tencent.poll_interval": 10.0,
            }
        ),
        timeout=30.0,
        transport=httpx2.MockTransport(forever_running_handler),
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(
            provider.transcribe, make_wav(0.2), language="Chinese", context=""
        )
        assert entered_poll.wait(2.0)
        provider.cancel()
        with pytest.raises(STTError, match="cancelled"):
            fut.result(timeout=2.0)
    provider.close()

    # Test timeout expiration when task remains in Status == 1
    provider_timeout = TencentASRProvider.create(
        make_getter(
            {
                "stt.tencent.secret_id": "id",
                "stt.tencent.secret_key": "key",
                "stt.tencent.poll_interval": 0.01,
            }
        ),
        timeout=0.05,
        transport=httpx2.MockTransport(forever_running_handler),
    )
    try:
        with pytest.raises(STTError, match="超时"):
            provider_timeout.transcribe(
                make_wav(0.2), language="Chinese", context=""
            )
    finally:
        provider_timeout.close()


def test_both_byok_providers_reject_invalid_wav_and_integrate_with_stt_plugin_batch(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_transport(_request: httpx2.Request) -> httpx2.Response:
        pytest.fail("Invalid WAV must fail before sending network requests")

    for provider in (
        AliyunParaformerProvider.create(
            make_getter(
                {
                    "stt.aliyun.api_key": "k",
                    "stt.aliyun.base_url": "https://example.com",
                }
            ),
            transport=httpx2.MockTransport(fail_transport),
        ),
        TencentASRProvider.create(
            make_getter(
                {"stt.tencent.secret_id": "id", "stt.tencent.secret_key": "key"}
            ),
            transport=httpx2.MockTransport(fail_transport),
        ),
    ):
        try:
            with pytest.raises(STTError, match="valid WAV"):
                provider.transcribe(b"not-a-wav", language="Chinese", context="")
        finally:
            provider.close()

    # Verify STTPlugin._batch accepts exact duration_ms and segments from both adapters
    aliyun_instance = AliyunParaformerProvider(
        make_getter({"stt.aliyun.api_key": "sk-test"}),
        ws_connect=lambda *_a, **_kw: FakeDashScopeSocket(
            on_finish_events=[
                {
                    "header": {"event": "result-generated"},
                    "payload": {
                        "output": {
                            "sentence": {
                                "begin_time": 100,
                                "end_time": 700,
                                "text": "百炼批处理集成",
                                "sentence_end": True,
                            }
                        }
                    },
                },
                {"header": {"event": "task-finished"}, "payload": {}},
            ]
        ),
    )

    def tencent_handler(req: httpx2.Request) -> httpx2.Response:
        if req.headers["x-tc-action"] == "CreateRecTask":
            return httpx2.Response(
                200, json={"Response": {"Data": {"TaskId": 1}}}
            )
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Data": {
                        "TaskId": 1,
                        "Status": 2,
                        "ResultDetail": [
                            {
                                "StartMs": 50,
                                "EndMs": 600,
                                "FinalSentence": "腾讯云批处理集成",
                            }
                        ],
                    }
                }
            },
        )

    tencent_instance = TencentASRProvider(
        make_getter(
            {
                "stt.tencent.secret_id": "id",
                "stt.tencent.secret_key": "key",
                "stt.tencent.poll_interval": 0.0,
            }
        ),
        transport=httpx2.MockTransport(tencent_handler),
    )

    plugin = STTPlugin()
    plugin.setup(
        plugin_context(tmp_path, "stt", services={"settings": FakeSettings()})
    )
    try:
        ctx = StepContext(
            "lecture",
            "prepare",
            "stt",
            "stt",
            None,
            GroupChannel(),
            CancellationEvent(),
        )
        # Odd sample count (12,345 samples @ 16kHz = 0.7715625s) to exercise <= 0.002s check
        pcm = b"\x00\x00" * 12345

        monkeypatch.setattr(
            "plugins.stt.plugin.providers.create_provider",
            lambda *_a, **_kw: aliyun_instance,
        )
        records_aliyun = plugin._transcribe(ctx, pcm, 10.0, 16000)
        assert records_aliyun == [
            {"start": 10.1, "end": 10.7, "text": "百炼批处理集成"}
        ]

        monkeypatch.setattr(
            "plugins.stt.plugin.providers.create_provider",
            lambda *_a, **_kw: tencent_instance,
        )
        records_tencent = plugin._transcribe(ctx, pcm, 20.0, 16000)
        assert records_tencent == [
            {"start": 20.05, "end": 20.6, "text": "腾讯云批处理集成"}
        ]
    finally:
        plugin.teardown()


@pytest.mark.parametrize(
    "status,expected_calls",
    [
        (400, 1),
        (401, 1),
        (429, 3),
        (503, 3),
    ],
)
def test_aliyun_http_retries_only_temporary_statuses(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    expected_calls: int,
) -> None:
    calls = 0

    def handler(_request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(status, json={"message": "gateway failure"})

    provider = AliyunParaformerProvider.create(
        make_getter(
            {
                "stt.aliyun.api_key": "sk-key",
                "stt.aliyun.base_url": "https://gateway.local",
                "stt.max_attempts": 3,
            }
        ),
        transport=httpx2.MockTransport(handler),
    )
    delays: list[float] = []
    monkeypatch.setattr(provider._cancel, "wait", lambda d: (delays.append(d), False)[1])
    try:
        with pytest.raises(STTError) as exc_info:
            provider.transcribe(make_wav(0.25), language="Chinese", context="")
        assert exc_info.value.status_code == status
    finally:
        provider.close()

    assert calls == expected_calls
    assert delays == [0.25 * 2**i for i in range(expected_calls - 1)]


def test_tencent_recovers_from_transient_503_during_polling_and_checks_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Missing credentials check
    unconfigured = TencentASRProvider.create(make_getter({}))
    try:
        with pytest.raises(STTError, match="stt.tencent.secret_id"):
            unconfigured.transcribe(make_wav(0.2), language="Chinese", context="")
    finally:
        unconfigured.close()

    # Transient 503 during DescribeTaskStatus recovers via retry
    calls: list[str] = []

    def flaky_handler(request: httpx2.Request) -> httpx2.Response:
        action = request.headers["x-tc-action"]
        calls.append(action)
        if action == "CreateRecTask":
            return httpx2.Response(
                200, json={"Response": {"Data": {"TaskId": 888}}}
            )
        if len(calls) == 2:
            return httpx2.Response(503, text="Service Temporarily Unavailable")
        return httpx2.Response(
            200,
            json={
                "Response": {
                    "Data": {
                        "TaskId": 888,
                        "Status": 2,
                        "ResultDetail": None,
                        "Result": "[0:00.050,0:00.400,0] 瞬态 503 恢复成功",
                    }
                }
            },
        )

    provider = TencentASRProvider.create(
        make_getter(
            {
                "stt.tencent.secret_id": "id",
                "stt.tencent.secret_key": "key",
                "stt.tencent.poll_interval": 0.0,
                "stt.max_attempts": 3,
            }
        ),
        transport=httpx2.MockTransport(flaky_handler),
    )
    monkeypatch.setattr(provider._cancel, "wait", lambda _d: False)
    try:
        res = provider.transcribe(make_wav(0.5), language="Chinese", context="")
    finally:
        provider.close()

    assert calls == ["CreateRecTask", "DescribeTaskStatus", "DescribeTaskStatus"]
    assert res["duration_ms"] == 500.0
    assert res["segments"] == [
        {"start_ms": 50.0, "end_ms": 400.0, "text": "瞬态 503 恢复成功"}
    ]
