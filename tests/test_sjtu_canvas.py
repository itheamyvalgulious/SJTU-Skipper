from __future__ import annotations

import httpx2

from integrations.sjtu_canvas_assistant.canvas_client import CanvasClient
from integrations.sjtu_canvas_assistant.models import VideoAuth, VideoAuthSource
from integrations.sjtu_canvas_assistant.video_client import SJTUVideoClient


def test_video_auth_source_serialization() -> None:
    auth = VideoAuth(source=VideoAuthSource.CANVAS_SESSIONLESS_LTI)
    assert auth.model_dump(mode="json")["source"] == "canvas_sessionless_lti"


def test_video_auth_environment_source() -> None:
    with SJTUVideoClient(
        "https://canvas.test",
        "canvas-token",
        video_token=" video-token ",
        video_course_id=" 1 ",
    ) as client:
        auth = client.current_auth()
        assert auth.source is VideoAuthSource.ENVIRONMENT
        assert auth.video_token == "video-token"
        assert auth.video_course_id == "1"


def test_external_workflow_state_is_open() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/api/v1/courses"
        return httpx2.Response(
            200, json=[{"id": 1, "workflow_state": "external-state"}]
        )

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        with CanvasClient("https://canvas.test", "token", http_client=http) as client:
            courses = client.list_courses()

    assert [(course.id, course.workflow_state) for course in courses] == [
        (1, "external-state")
    ]
