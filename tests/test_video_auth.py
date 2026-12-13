from __future__ import annotations

from contextlib import ExitStack, contextmanager
from unittest.mock import Mock

import httpx2
import pytest

from integrations.sjtu_canvas import InputError, SJTUCatalog
from integrations.sjtu_canvas_assistant.exceptions import VideoAuthError
from integrations.sjtu_canvas_assistant.models import VideoAuthSource
from integrations.sjtu_canvas_assistant.video_client import (
    NEW_VIDEO_LAUNCH_CONTEXT_URL,
    NEW_VIDEO_LIST_URL,
    NEW_VIDEO_URLS_URL,
    VIDEO_INFO_URL,
    VIDEO_LIST_URL,
    SJTUVideoClient,
)


class VideoPortal:
    def __init__(self, stage: str, failures: list[tuple[int, dict]]) -> None:
        self.stage = stage
        self.failures = failures
        self.launches = 0
        self.operations = 0
        self.request_tokens: list[str] = []
        self.empty_streams = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path.endswith("/external_tools/sessionless_launch"):
            self.launches += 1
            if self.stage == "launch" and self.failures:
                status, payload = self.failures.pop(0)
                return httpx2.Response(status, json=payload)
            return httpx2.Response(200, json={"url": "https://canvas.test/lti"})
        if path == "/lti":
            return httpx2.Response(
                200,
                text='<form action="https://video.test/jy-lti-adapter/init"></form>',
            )
        if path == "/jy-lti-adapter/init":
            return httpx2.Response(
                200, text='<form action="https://video.test/adapter/launch"></form>'
            )
        if path == "/adapter/launch":
            return httpx2.Response(
                302,
                headers={
                    "location": f"https://video.test/ui/#/?jwt_token=eyJfresh-{self.launches}"
                },
            )
        if path == httpx2.URL(NEW_VIDEO_LAUNCH_CONTEXT_URL).path:
            return httpx2.Response(
                200,
                json={"code": 0, "data": {"canvasRecord": {"teachingClassId": "42"}}},
            )
        if path in {
            httpx2.URL(NEW_VIDEO_LIST_URL).path,
            httpx2.URL(NEW_VIDEO_URLS_URL).path,
        }:
            self.operations += 1
            self.request_tokens.append(request.headers["jwt-token"])
            if self.stage == "operation" and self.failures:
                status, payload = self.failures.pop(0)
                return httpx2.Response(status, json=payload)
            if path == httpx2.URL(NEW_VIDEO_LIST_URL).path:
                data = {"records": [{"id": "video-1", "subjName": "课程名称"}]}
            else:
                data = {
                    "courseVodViewList": []
                    if self.empty_streams
                    else [
                        {"viewNum": 1, "url": "https://media.test/main.m3u8"},
                        {"viewNum": 2, "url": "https://media.test/screen.m3u8"},
                    ]
                }
            return httpx2.Response(200, json={"code": 0, "data": data})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")


@contextmanager
def catalog_with_portal(monkeypatch, portal):
    with ExitStack() as stack:
        clients: list[SJTUVideoClient] = []

        def create_client(**kwargs):
            http = stack.enter_context(
                httpx2.Client(transport=httpx2.MockTransport(portal))
            )
            client = SJTUVideoClient(**kwargs, http_client=http)
            client.close = Mock(wraps=client.close)
            clients.append(client)
            return client

        monkeypatch.setattr("integrations.sjtu_canvas.SJTUVideoClient", create_client)
        catalog = stack.enter_context(
            SJTUCatalog(token="test-token", base_url="https://canvas.test")
        )
        yield catalog, clients


def fetch_recording(catalog, caller):
    if caller == "list_recordings":
        return catalog.list_recordings("94992")
    return getattr(catalog, caller)("94992", "video-1")


def assert_recording_result(result, caller):
    if caller == "list_recordings":
        assert result[0]["video_id"] == "video-1"
        assert result[0]["name"] == "课程名称"
    elif caller == "get_recording_url":
        assert result == "https://media.test/main.m3u8"
    else:
        assert result == {
            "1": "https://media.test/main.m3u8",
            "2": "https://media.test/screen.m3u8",
        }


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
@pytest.mark.parametrize("stage", ["launch", "operation"])
def test_first_auth_failure_renews_once_then_succeeds(monkeypatch, caller, stage):
    portal = VideoPortal(stage, [(401, {"message": "expired"})])
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        unaffected = catalog._video_client_for("other")
        unaffected.video_token = "unaffected-token"
        unaffected.video_course_id = "other-video-course"
        result = fetch_recording(catalog, caller)
        assert_recording_result(result, caller)
        assert portal.launches == 2
        assert len(clients) == 3
        clients[1].close.assert_called_once()
        assert catalog._video_clients["94992"] is clients[2]
        assert catalog._video_clients["other"] is unaffected
        assert unaffected.video_token == "unaffected-token"
        unaffected.close.assert_not_called()
        if stage == "operation":
            assert portal.request_tokens == ["eyJfresh-1", "eyJfresh-2"]


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
@pytest.mark.parametrize("stage", ["launch", "operation"])
@pytest.mark.parametrize("status", [401, 403])
def test_exhausted_auth_retry_stops_and_discards_failed_course(
    monkeypatch, caller, stage, status
):
    portal = VideoPortal(stage, [(status, {"message": "denied"})] * 2)
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        unaffected = catalog._video_client_for("other")
        unaffected.video_token = "unaffected-token"
        with pytest.raises(InputError):
            fetch_recording(catalog, caller)
        assert portal.launches == 2
        assert len(clients) == 3
        assert "94992" not in catalog._video_clients
        clients[1].close.assert_called_once()
        clients[2].close.assert_called_once()
        assert catalog._video_clients["other"] is unaffected
        unaffected.close.assert_not_called()
        # A later user request can authenticate again after the failures stop.
        assert_recording_result(fetch_recording(catalog, caller), caller)
        assert portal.launches == 3


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
@pytest.mark.parametrize("code", [401, "403"])
def test_json_auth_failure_renews_instead_of_returning_empty(monkeypatch, caller, code):
    portal = VideoPortal("operation", [(200, {"code": code, "message": "expired"})])
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        assert_recording_result(fetch_recording(catalog, caller), caller)
        assert portal.request_tokens == ["eyJfresh-1", "eyJfresh-2"]
        assert len(clients) == 2


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
@pytest.mark.parametrize(
    "stage, failure",
    [
        ("launch", (500, {"message": "service failure"})),
        ("operation", (500, {"message": "service failure"})),
        (
            "operation",
            (200, {"code": 500, "message": "service failure"}),
        ),
        (
            "operation",
            (200, {"success": False, "message": "service failure"}),
        ),
    ],
)
def test_permanent_service_failure_does_not_renew(monkeypatch, caller, stage, failure):
    portal = VideoPortal(stage, [failure])
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        with pytest.raises(InputError):
            fetch_recording(catalog, caller)
        assert portal.launches == 1
        assert len(clients) == 1
        clients[0].close.assert_not_called()


def test_cached_auth_is_replaced_before_expired_request_retries(monkeypatch):
    portal = VideoPortal("operation", [(401, {"message": "expired"})])
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        stale = catalog._video_client_for("94992")
        stale.video_token = "eyJstale"
        stale.video_course_id = "stale-course"
        assert_recording_result(catalog.list_recordings("94992"), "list_recordings")
        assert portal.request_tokens == ["eyJstale", "eyJfresh-1"]
        assert portal.launches == 1
        assert len(clients) == 2
        stale.close.assert_called_once()


def test_failed_forced_renewal_clears_previous_auth():
    portal = VideoPortal("launch", [(401, {"message": "denied"})])
    with (
        httpx2.Client(transport=httpx2.MockTransport(portal)) as http,
        SJTUVideoClient(
            "https://canvas.test",
            "test-token",
            video_token="eyJstale",
            video_course_id="stale-course",
            http_client=http,
        ) as client,
    ):
        client._is_new_system = True
        assert client.resolve_course_video_auth(94992).video_token == "eyJstale"
        assert portal.launches == 0
        with pytest.raises(VideoAuthError):
            client.resolve_course_video_auth(94992, force=True)
        assert client.current_auth().video_token == ""
        assert client.current_auth().video_course_id == ""
        assert client.current_auth().source is VideoAuthSource.NONE
        assert client._is_new_system is False


@pytest.mark.parametrize("caller", ["get_recording_url", "get_recording_streams"])
def test_empty_streams_do_not_trigger_authorization_renewal(monkeypatch, caller):
    portal = VideoPortal("operation", [])
    portal.empty_streams = True
    with catalog_with_portal(monkeypatch, portal) as (catalog, clients):
        if caller == "get_recording_url":
            with pytest.raises(InputError):
                fetch_recording(catalog, caller)
        else:
            assert fetch_recording(catalog, caller) == {}
        assert portal.launches == 1
        assert portal.operations == 1
        assert len(clients) == 1


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
def test_expired_legacy_auth_renews_through_fresh_launch(monkeypatch, caller):
    portal = VideoPortal("operation", [])
    legacy_requests = []

    def handler(request):
        if request.url.path in {
            httpx2.URL(VIDEO_LIST_URL).path,
            httpx2.URL(VIDEO_INFO_URL).path,
        }:
            legacy_requests.append(request.headers["token"])
            return httpx2.Response(200, json={"code": 401, "message": "expired"})
        return portal(request)

    with catalog_with_portal(monkeypatch, handler) as (catalog, clients):
        stale = catalog._video_client_for("94992")
        stale.video_token = "legacy-stale"
        stale.video_course_id = "legacy-course"
        assert_recording_result(fetch_recording(catalog, caller), caller)
        assert legacy_requests == ["legacy-stale"]
        assert portal.request_tokens == ["eyJfresh-1"]
        assert portal.launches == 1
        assert len(clients) == 2
        stale.close.assert_called_once()


@pytest.mark.parametrize(
    "caller", ["list_recordings", "get_recording_url", "get_recording_streams"]
)
def test_network_failure_does_not_renew_authorization(monkeypatch, caller):
    portal = VideoPortal("operation", [])

    def handler(request):
        if request.url.path in {
            httpx2.URL(NEW_VIDEO_LIST_URL).path,
            httpx2.URL(NEW_VIDEO_URLS_URL).path,
        }:
            raise httpx2.ReadTimeout("no response", request=request)
        return portal(request)

    with catalog_with_portal(monkeypatch, handler) as (catalog, clients):
        with pytest.raises(InputError):
            fetch_recording(catalog, caller)
        assert portal.launches == 1
        assert len(clients) == 1
        clients[0].close.assert_not_called()
