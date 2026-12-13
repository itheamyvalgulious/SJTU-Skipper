from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest

from plugins.stt.client import STTClient
from plugins.stt.errors import STTError
from plugins.stt.plugin import _SETTING_SPECS
from tests.support import FakeSettings


def observe_retry_wait(
    monkeypatch: pytest.MonkeyPatch, cancel: threading.Event
) -> threading.Event:
    entered = threading.Event()
    wait = cancel.wait

    def wait_for_cancel(_delay: float) -> bool:
        entered.set()
        assert wait(2)
        return True

    monkeypatch.setattr(cancel, "wait", wait_for_cancel)
    return entered


def test_http_metadata_precedes_binary_audio() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json={
                "duration_ms": 1,
                "segments": [],
                "model": "m",
                "language": "English",
            },
        )

    client = STTClient("http://test", transport=httpx2.MockTransport(handler))
    try:
        client.transcribe(b"RIFF\x00\xff", language="English", context="calculus")
    finally:
        client.close()
    body = seen[0].content
    assert body.index(b'name="metadata"') < body.index(b'name="audio"')
    assert b"RIFF\x00\xff" in body
    assert b'"context": "calculus"' in body
    assert b'"language": "English"' in body


@pytest.mark.parametrize("limit", [None, 1, 2, 7])
@pytest.mark.parametrize(
    "status,attempts",
    [(400, 1), (401, 1), (403, 1), (500, 1), (429, 5), (502, 5), (503, 5), (504, 5)],
)
def test_bounded_structured_retry(
    monkeypatch: pytest.MonkeyPatch, status: int, attempts: int, limit: int | None
) -> None:
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.content)
        return httpx2.Response(status, json={"error": {"message": "Rejected."}})

    settings = {"stt.server_url": "http://test"}
    if limit is not None:
        settings["stt.max_attempts"] = limit
        if attempts > 1:
            attempts = limit
    client = STTClient.create(
        FakeSettings(settings, specs=_SETTING_SPECS).get,
        transport=httpx2.MockTransport(handler),
    )
    delays: list[float] = []
    monkeypatch.setattr(client._cancel, "wait", delays.append)
    try:
        with pytest.raises(STTError) as error:
            client.transcribe(b"wav", language="Chinese", context="")
        assert error.value.status_code == status
        assert len(calls) == attempts
        assert delays == [0.25 * 2**i for i in range(attempts - 1)]
        assert all(b"wav" in body for body in calls)
    finally:
        client.close()


@pytest.mark.parametrize(
    "failure,message,attempts",
    [
        (httpx2.ReadTimeout, "Read timed out.", 5),
        (httpx2.WriteTimeout, "Write timed out.", 5),
        (
            httpx2.RemoteProtocolError,
            "Server disconnected without sending a response.",
            5,
        ),
        (httpx2.RemoteProtocolError, "Invalid HTTP status line.", 5),
        (httpx2.UnsupportedProtocol, "Unsupported protocol.", 1),
        (None, "invalid transcription", 1),
    ],
)
def test_http_transport_error_retries(
    monkeypatch: pytest.MonkeyPatch,
    failure: type[httpx2.HTTPError] | None,
    message: str,
    attempts: int,
) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if failure is not None:
            raise failure(message, request=request)
        return httpx2.Response(200, text="not JSON")

    client = STTClient("http://test", transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(client._cancel, "wait", lambda _delay: False)
    try:
        with pytest.raises(STTError) as error:
            client.transcribe(b"wav", language="Chinese", context="")
        assert calls == attempts
        assert isinstance(error.value.__cause__, failure or ValueError)
    finally:
        client.close()


def test_http_close_interrupts_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def handler(_request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(503, text="Unavailable.")

    client = STTClient("http://test", transport=httpx2.MockTransport(handler))
    entered = observe_retry_wait(monkeypatch, client._cancel)
    with ThreadPoolExecutor() as executor:
        result = executor.submit(
            client.transcribe, b"wav", language="Chinese", context=""
        )
        try:
            assert entered.wait(2)
        finally:
            client.close()
        with pytest.raises(STTError):
            result.result(timeout=2)
    assert calls == 1


@pytest.mark.parametrize("duration_ms", [500, 400])
def test_step_transcription_offsets_tail_and_rejects_incomplete_upload(
    tmp_path, monkeypatch, duration_ms
):
    import io
    import wave

    from core.context import DEFAULT_USER_ID
    from core.scheduler import GroupChannel, Scope, StepContext
    from core.scheduler.models import CancellationEvent
    from plugins.stt.plugin import STTPlugin
    from tests.support import FakeSettings, plugin_context

    calls = []
    closed = []

    class Provider:
        max_window = 1

        def metadata(self, context):
            return {}

        def transcribe(self, data):
            with wave.open(io.BytesIO(data), "rb") as wav:
                calls.append(wav.getnframes())
            return {
                "duration_ms": duration_ms,
                "segments": [{"start_ms": 0, "end_ms": 500, "text": " Tail "}],
            }

        def close(self):
            closed.append(True)

    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider",
        lambda *args, **kwargs: Provider(),
    )
    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    try:
        ctx = StepContext(
            DEFAULT_USER_ID,
            Scope(id="lecture"),
            "prepare",
            "stt",
            "stt",
            None,
            GroupChannel(),
            CancellationEvent(),
        )
        if duration_ms == 400:
            with pytest.raises(STTError):
                plugin._transcribe(ctx, b"\x00\x00" * 8000, 12, 16000)
        else:
            assert plugin._transcribe(ctx, b"\x00\x00" * 8000, 12, 16000) == [
                {"start": 12, "end": 12.5, "text": "Tail"}
            ]
        assert calls == [8000]
        assert closed == [True]
    finally:
        plugin.teardown()
