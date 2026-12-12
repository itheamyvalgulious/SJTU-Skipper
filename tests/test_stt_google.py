from __future__ import annotations

import io
import json
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx2
import pytest

from plugins.stt import google_cloud
from plugins.stt.credentials import GoogleTokenProvider
from plugins.stt.errors import STTError
from plugins.stt.google_cloud import GoogleProvider
from plugins.stt.plugin import _SETTING_SPECS
from tests.support import FakeSettings
from tests.test_stt import observe_retry_wait


def getter(values: dict[str, Any]):
    return FakeSettings(values, specs=_SETTING_SPECS).get


def make_wav(seconds: float, *, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


class FakeAuth:
    def __init__(self, **_kwargs: Any) -> None:
        self.closed = False

    @property
    def project_id(self) -> str:
        return "proj"

    def token(self) -> str:
        return "token"

    def close(self) -> None:
        self.closed = True


def test_google_provider_returns_canonical_batch_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json={
                "results": [
                    {
                        "resultEndOffset": "0.800s",
                        "languageCode": "cmn-Hans-CN",
                        "alternatives": [{"transcript": "第一段", "confidence": 0.8}],
                    },
                    {
                        "resultEndOffset": "1.500s",
                        "languageCode": "cmn-Hans-CN",
                        "alternatives": [{"transcript": "第二段"}],
                    },
                ]
            },
        )

    values = {
        "stt.google.credentials_json": "{}",
        "stt.google.project_id": "proj",
        "stt.google.location": "us",
        "stt.google.model": "chirp_3",
        "stt.google.language_code": "cmn-Hans-CN",
        "stt.google.enable_punctuation": True,
    }
    monkeypatch.setattr(google_cloud, "GoogleTokenProvider", FakeAuth)
    provider = GoogleProvider(getter(values), transport=httpx2.MockTransport(handler))
    try:
        result = provider.transcribe(make_wav(1.5), language="cmn-Hans-CN", context="")
    finally:
        provider.close()

    assert result == {
        "duration_ms": 1500,
        "model": "chirp_3",
        "language": "cmn-Hans-CN",
        "segments": [
            {"start_ms": 0, "end_ms": 800, "text": "第一段"},
            {"start_ms": 800, "end_ms": 1500, "text": "第二段"},
        ],
    }
    request = seen[0]
    assert str(request.url) == (
        "https://us-speech.googleapis.com/v2/projects/proj"
        "/locations/us/recognizers/_:recognize"
    )
    assert request.headers["authorization"] == "Bearer token"
    payload = json.loads(request.content)
    assert payload["config"]["autoDecodingConfig"] == {}
    assert payload["config"]["languageCodes"] == ["cmn-Hans-CN"]
    assert payload["config"]["model"] == "chirp_3"
    assert payload["config"]["features"]["enableAutomaticPunctuation"] is True
    assert payload["content"]


@pytest.mark.parametrize("field", ["config.model", "location"])
def test_google_rejects_invalid_config(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    requests = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        detail = {
            "@type": "type.googleapis.com/google.rpc.BadRequest",
            "fieldViolations": [{"field": field}],
        }
        return httpx2.Response(400, json={"error": {"details": [detail]}})

    monkeypatch.setattr(google_cloud, "GoogleTokenProvider", FakeAuth)
    provider = GoogleProvider(
        getter({"stt.google.location": "global", "stt.google.model": "chirp_3"}),
        transport=httpx2.MockTransport(handler),
    )
    try:
        with pytest.raises(STTError) as error:
            provider.transcribe(make_wav(0.1), language="cmn-Hans-CN", context="")
        assert error.value.status_code == 400
        (request,) = requests
        assert request.url.host == "speech.googleapis.com"
        assert json.loads(request.content)["config"]["model"] == "chirp_3"
    finally:
        provider.close()


@pytest.mark.parametrize("limit", [None, 1, 2])
@pytest.mark.parametrize(
    "failure,attempts",
    [
        (429, 5),
        (503, 5),
        (400, 1),
        (401, 1),
        (403, 1),
        ("read", 5),
        ("write", 5),
        ("protocol", 5),
        ("disconnect", 5),
        ("malformed JSON", 1),
        ("malformed results", 1),
    ],
)
def test_google_retries_only_temporary_failures(
    monkeypatch: pytest.MonkeyPatch,
    failure: int | str,
    attempts: int,
    limit: int | None,
) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if isinstance(failure, int):
            if failure == 503:
                return httpx2.Response(failure, text="Unavailable.")
            return httpx2.Response(failure, json={"error": {"message": "Rejected."}})
        if failure == "read":
            raise httpx2.ReadTimeout("Read timed out.", request=request)
        if failure == "write":
            raise httpx2.WriteTimeout("Write timed out.", request=request)
        if failure == "disconnect":
            raise httpx2.RemoteProtocolError("Server disconnected", request=request)
        if failure == "protocol":
            raise httpx2.RemoteProtocolError("Invalid HTTP.", request=request)
        if failure == "malformed results":
            return httpx2.Response(200, json={"results": "not a list"})
        return httpx2.Response(200, text="not JSON")

    monkeypatch.setattr(google_cloud, "GoogleTokenProvider", FakeAuth)
    settings = {} if limit is None else {"stt.max_attempts": limit}
    if limit is not None and attempts > 1:
        attempts = limit
    provider = GoogleProvider(getter(settings), transport=httpx2.MockTransport(handler))
    speech = provider._speech_client("cmn-Hans-CN")
    delays: list[float] = []
    monkeypatch.setattr(speech._cancel, "wait", delays.append)
    try:
        with pytest.raises(STTError) as error:
            provider.transcribe(make_wav(0.1), language="cmn-Hans-CN", context="")
        if isinstance(failure, int):
            assert error.value.status_code == failure
        assert calls == attempts
        assert delays == [0.25 * 2**i for i in range(attempts - 1)]
    finally:
        provider.close()


def test_google_close_interrupts_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def handler(_request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(503, text="Unavailable.")

    monkeypatch.setattr(google_cloud, "GoogleTokenProvider", FakeAuth)
    provider = GoogleProvider(getter({}), transport=httpx2.MockTransport(handler))
    speech = provider._speech_client("cmn-Hans-CN")
    entered = observe_retry_wait(monkeypatch, speech._cancel)
    with ThreadPoolExecutor() as executor:
        result = executor.submit(
            provider.transcribe, make_wav(0.1), language="cmn-Hans-CN", context=""
        )
        try:
            assert entered.wait(2)
        finally:
            provider.close()
        with pytest.raises(STTError):
            result.result(timeout=2)
    assert calls == 1


def test_google_provider_rejects_non_wav_payload() -> None:
    def unexpected_request(_request: httpx2.Request) -> httpx2.Response:
        pytest.fail("Invalid audio must not reach the provider.")

    provider = GoogleProvider(
        getter({"stt.google.project_id": "proj"}),
        transport=httpx2.MockTransport(unexpected_request),
    )
    try:
        with pytest.raises(STTError):
            provider.transcribe(b"not a wav", language="cmn-Hans-CN", context="")
    finally:
        provider.close()


def test_google_provider_configuration_is_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "missing.json"))
    assert GoogleProvider.configured(getter({})) is False
    assert (
        GoogleProvider.configured(getter({"stt.google.credentials_json": "{}"})) is True
    )
    assert (
        GoogleProvider.configured(
            getter({"stt.google.credentials_file": str(tmp_path / "sa.json")})
        )
        is True
    )

    adc = tmp_path / "adc.json"
    adc.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))
    assert GoogleProvider.configured(getter({})) is True


def test_google_token_provider_refreshes_authorized_user() -> None:
    urls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        urls.append(str(request.url))
        return httpx2.Response(
            200,
            json={
                "access_token": "tok",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )

    info = {
        "type": "authorized_user",
        "client_id": "cid",
        "client_secret": "secret",
        "refresh_token": "refresh",
    }
    provider = GoogleTokenProvider(
        credentials_json=json.dumps(info),
        transport=httpx2.MockTransport(handler),
    )
    try:
        assert provider.token() == "tok"
    finally:
        provider.close()
    assert urls == ["https://oauth2.googleapis.com/token"]
