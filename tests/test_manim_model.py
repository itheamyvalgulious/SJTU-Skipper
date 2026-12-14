import base64
import json
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, call

import pytest

from core.agent_types import IPCMethod
from core.scheduler import CancellationEvent, Scope, StepContext, StepOutcome
from plugins.manim.log import GenerationLog, capture
from plugins.manim.model import MANIM_ROLE, configured_model


@pytest.fixture
def ctx():
    return StepContext(
        user_id="student",
        scope=Scope(kind="class", id="lecture"),
        phase="manim",
        step_id="generate",
        group_id="generate",
        workspace=None,
        channel=None,
        cancel_event=CancellationEvent(),
    )


@pytest.fixture
def catalog():
    return {
        "roles": {
            MANIM_ROLE: {"provider": "saved", "model": "v1", "thinkingLevel": "high"}
        },
        "providers": [
            {
                "id": "saved",
                "configured": True,
                "baseUrl": "https://example.invalid",
                "apiKey": "private",
                "models": [{"id": "v1", "input": ["text", "image"], "maxTokens": 8192}],
            }
        ],
    }


def runtime(catalog, *responses):
    llm = Mock()
    replies = iter(responses)

    def stream(method, **params):
        assert method == IPCMethod.GENERATE
        params["on_sent"]()
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        if callable(result):
            result = yield from result(params)
        if result is not None:
            yield {"type": "result", "result": result}

    llm.call.return_value = catalog
    llm.stream.side_effect = stream
    return llm


DONE = {"content": "Outline", "finish_reason": "stop"}
TIMEOUT = {"error": {"code": "generation_timeout"}, "finish_reason": "aborted"}
TRUNCATED = {"content": "Partial", "finish_reason": "length"}


def delta(text):
    return {"type": "event", "name": "llm.delta", "data": {"text": text}}


def test_live_preview_only_shows_text_and_final_result_replaces_it(ctx, catalog):
    log = GenerationLog(ctx, "run", Mock())
    ready, release = Event(), Event()

    def pending(params):
        yield delta("A1")
        yield {"type": "event", "name": "llm.reasoning", "data": {"text": "secret"}}
        ready.set()
        assert release.wait(5)
        yield delta("A2")
        return DONE

    llm = runtime(catalog, pending)
    model = configured_model(llm, ctx)

    def generate():
        with capture(log):
            return model.generate(
                "course-understanding", "private", {"source": "notes"}
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(generate)
        try:
            assert ready.wait(5)
            preview = log.snapshot(0)
            (live,) = preview["blocks"]
            assert live["kind"] == "text"
            assert live["name"] == "course-understanding"
            assert live["status"] == "streaming"
            assert live["text"] == "A1"
            for hidden in ("secret", "private", "notes"):
                assert hidden not in str(preview)
        finally:
            release.set()
        assert result.result(timeout=5) == "Outline"
    (final,) = log.snapshot(preview["cursor"])["blocks"]
    assert final["id"] == live["id"]
    assert final["status"] == "completed"
    assert final["text"] == "Outline"
    llm.call.assert_called_once_with(IPCMethod.CATALOG)


@pytest.mark.parametrize("cancelled", [False, True])
def test_missing_result_never_publishes_preview_or_replays(ctx, catalog, cancelled):
    def incomplete(params):
        yield delta("partial")
        if cancelled:
            ctx.cancel_event.set()

    llm = runtime(catalog, incomplete, DONE)
    log = GenerationLog(ctx, "run", Mock())
    with capture(log), pytest.raises(CancelledError if cancelled else RuntimeError):
        configured_model(llm, ctx).generate("plan", "Plan", {})
    (block,) = log.snapshot(0)["blocks"]
    assert block["text"] == "partial"
    assert block["status"] == ("cancelled" if cancelled else "failed")
    llm.stream.assert_called_once()
    llm.call.assert_called_once_with(IPCMethod.CATALOG)


def test_role_snapshot_pins_execution_and_separates_cached_results(ctx, catalog):
    llm = runtime(catalog, DONE)
    model = configured_model(llm, ctx)
    key = model.identity
    assert key["model"] == "saved/v1"
    assert key["endpoint"] == "https://example.invalid"
    assert key["reasoning"] == "high"
    assert "private" not in json.dumps(key)
    provider = catalog["providers"][0]
    definition = provider["models"][0]
    for target, field, changed in (
        (provider, "baseUrl", "https://other.invalid"),
        (catalog["roles"][MANIM_ROLE], "thinkingLevel", "off"),
        (definition, "input", ["text"]),
        (definition, "maxTokens", 4096),
    ):
        original = target[field]
        target[field] = changed
        assert configured_model(llm, ctx).identity != key
        target[field] = original

    assert (
        model.generate("course-understanding", "Plan", {"source": "讲义"}) == "Outline"
    )
    params = llm.stream.call_args.kwargs
    assert params["role"] == MANIM_ROLE
    assert params["expected_model"] == "saved/v1"
    assert params["expected_reasoning"] == "high"
    assert params["class_id"] == "lecture"
    assert params["timeout_ms"] == 600_000
    assert params["max_tokens"] == 8192
    assert "private" not in str(params)
    system, user = params["messages"]
    assert system == {"role": "system", "content": "Plan"}
    assert json.loads(user["content"]) == {"source": "讲义"}


@pytest.mark.parametrize("missing", ["role", "provider", "credentials", "model"])
def test_unavailable_role_stops_before_generation(ctx, catalog, missing):
    if missing == "role":
        catalog["roles"].clear()
    elif missing == "provider":
        catalog["providers"].clear()
    elif missing == "credentials":
        catalog["providers"][0]["configured"] = False
    else:
        catalog["providers"][0]["models"].clear()
    llm = runtime(catalog)
    with pytest.raises(RuntimeError):
        configured_model(llm, ctx)
    llm.call.assert_called_once_with(IPCMethod.CATALOG)
    llm.stream.assert_not_called()


def test_timeout_backoff_uses_new_sessions_and_releases_callbacks(ctx, catalog):
    log = GenerationLog(ctx, "run", Mock())
    ctx.cancel_event.wait = Mock(return_value=False)
    ctx.report_outcome = Mock()

    def timeout(params):
        yield delta("first attempt")
        return TIMEOUT

    llm = runtime(catalog, timeout, TimeoutError(), DONE)
    model = configured_model(llm, ctx)
    with capture(log):
        assert model.generate("plan", "Plan", {}) == "Outline"
    first, second, final = log.snapshot(0)["blocks"]
    assert first["text"] == "first attempt"
    assert first["status"] == second["status"] == "failed"
    assert first["error"] and second["error"]
    assert final["status"] == "completed"
    assert final["text"] == "Outline"
    assert ctx.report_outcome.call_args_list == [
        call(StepOutcome.RETRY, reason="timeout"),
        call(StepOutcome.RETRY, reason="timeout"),
    ]
    assert ctx.cancel_event.wait.call_args_list == [call(1), call(2)]
    requests = llm.stream.call_args_list
    assert len({request.kwargs["session_id"] for request in requests}) == 3
    ctx.cancel_event.set()
    llm.cancel.assert_not_called()


def test_third_timeout_ends_request(ctx, catalog):
    ctx.cancel_event.wait = Mock(return_value=False)
    ctx.report_outcome = Mock()
    llm = runtime(catalog, TIMEOUT, TIMEOUT, TIMEOUT, DONE)
    with pytest.raises(TimeoutError):
        configured_model(llm, ctx).generate("plan", "Plan", {})
    assert ctx.cancel_event.wait.call_args_list == [call(1), call(2)]
    assert llm.stream.call_count == 3
    assert ctx.report_outcome.call_count == 2


def test_cancellation_during_backoff_prevents_next_request(ctx, catalog):
    def cancel(delay):
        ctx.cancel_event.set()
        return True

    ctx.cancel_event.wait = cancel
    ctx.report_outcome = Mock()
    llm = runtime(catalog, TIMEOUT, DONE)
    with pytest.raises(CancelledError):
        configured_model(llm, ctx).generate("plan", "Plan", {})
    assert llm.stream.call_count == 1
    ctx.report_outcome.assert_not_called()
    llm.cancel.assert_not_called()


@pytest.mark.parametrize("late_success", [True, False])
def test_cancellation_targets_only_active_request(ctx, catalog, late_success):
    def interrupt(params):
        yield delta("partial")
        ctx.cancel_event.set()
        llm.cancel.assert_called_once_with(params["session_id"])
        if late_success:
            return DONE
        raise RuntimeError("aborted")

    llm = runtime(catalog, DONE, interrupt)
    model = configured_model(llm, ctx)
    log = GenerationLog(ctx, "run", Mock())
    with capture(log):
        assert model.generate("plan", "Plan", {}) == "Outline"
        before = log.snapshot(0)
        with pytest.raises(CancelledError):
            model.generate("scene", "Scene", {})
        with pytest.raises(CancelledError):
            model.generate("scene", "Scene", {})
    assert llm.stream.call_count == 2
    (cancelled,) = log.snapshot(before["cursor"])["blocks"]
    assert cancelled["id"] != before["blocks"][0]["id"]
    assert cancelled["status"] == "cancelled"
    assert cancelled["text"] == "partial"


@pytest.mark.parametrize(
    "reply",
    [
        TRUNCATED,
        {"error": {"code": "token_limit"}},
        {"error": {"code": "generation_timeout", "retryable": False}},
        {"error": {"code": "transient_provider"}},
        {"error": "no credentials", **DONE},
        {"finish_reason": "stop", "content": "  "},
        {"finish_reason": "aborted", "content": "partial"},
        {"content": "partial"},
        RuntimeError("model changed"),
    ],
)
def test_incomplete_or_failed_requests_do_not_retry_at_cap(ctx, catalog, reply):
    llm = runtime(catalog, reply, DONE)
    log = GenerationLog(ctx, "run", Mock())
    ctx.report_outcome = Mock()
    with capture(log), pytest.raises(RuntimeError):
        configured_model(llm, ctx).generate("plan", "Plan", {})
    (failed,) = log.snapshot()["blocks"]
    assert failed["status"] == "failed"
    assert failed["error"]
    assert "no credentials" not in str(failed)
    assert "model changed" not in str(failed)
    assert failed["text"] == ""
    ctx.report_outcome.assert_not_called()
    assert llm.stream.call_count == 1
    ctx.cancel_event.set()
    llm.cancel.assert_not_called()


@pytest.mark.parametrize("first", [TRUNCATED, {"error": {"code": "token_limit"}}])
@pytest.mark.parametrize("second", [DONE, TRUNCATED])
def test_truncation_increases_limit_once_without_resetting_timeouts(
    ctx, catalog, first, second
):
    catalog["providers"][0]["models"][0]["maxTokens"] = 90_000
    ctx.cancel_event.wait = Mock(return_value=False)
    ctx.report_outcome = Mock()
    llm = runtime(catalog, TIMEOUT, first, TIMEOUT, second)
    model = configured_model(llm, ctx)
    if second == DONE:
        assert model.generate("scene", "Scene", {}) == "Outline"
    else:
        with pytest.raises(RuntimeError):
            model.generate("scene", "Scene", {})
    assert ctx.report_outcome.call_args_list == [
        call(StepOutcome.RETRY, reason="timeout"),
        call(StepOutcome.RETRY, reason="token_limit"),
        call(StepOutcome.RETRY, reason="timeout"),
    ]
    limits = [request.kwargs["max_tokens"] for request in llm.stream.call_args_list]
    assert limits == [65_536, 65_536, 90_000, 90_000]
    assert ctx.cancel_event.wait.call_args_list == [call(1), call(2)]


def test_vision_preserves_frame_order_and_rejects_invalid_images(ctx, catalog):
    llm = runtime(catalog, DONE)
    model = configured_model(llm, ctx)
    assert model.supports_images is True
    frames = (b"\x89PNG\r\n\x1a\nfirst", b"\x89PNG\r\n\x1a\nsecond")
    data = {"frames_with_timestamps": [1, 2]}
    assert model.generate("visual-review", "Review", data, images=frames) == "Outline"
    assert "board_recognition" not in llm.stream.call_args.kwargs
    text, *parts = llm.stream.call_args.kwargs["messages"][1]["content"]
    assert json.loads(text["text"]) == data
    for frame, part in zip(frames, parts, strict=True):
        assert part["type"] == "image_url"
        prefix, encoded = part["image_url"]["url"].split(",")
        assert prefix == "data:image/png;base64"
        assert base64.b64decode(encoded) == frame
    with pytest.raises(ValueError):
        model.generate("visual-review", "Review", data, images=(b"not png",))
    assert llm.stream.call_count == 1


def test_text_model_never_sends_frames_or_fabricates_review(ctx, catalog):
    del catalog["providers"][0]["models"][0]["input"]
    del catalog["roles"][MANIM_ROLE]["thinkingLevel"]
    llm = runtime(catalog, DONE)
    model = configured_model(llm, ctx)
    assert model.supports_images is False
    with pytest.raises(RuntimeError):
        model.generate("visual-review", "Review", {}, images=(b"frame",))
    llm.call.assert_called_once_with(IPCMethod.CATALOG)
    llm.stream.assert_not_called()
    assert model.generate("plan", "Plan", {}) == "Outline"
    assert llm.stream.call_args.kwargs["expected_reasoning"] is None
