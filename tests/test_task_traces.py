from __future__ import annotations

import json
import shutil
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.trace.v1.trace_pb2 import Status

from config import AppConfig
from core.agent_types import ExecutionBlockStatus, IPCMethod
from core.runtime import build_runtime
from core.scheduler import StepContext, StepGroupSpec, StepSpec, TaskState
from plugins.agent import AgentPlugin
from plugins.llm_core.plugin import LLMPlugin
from plugins.manim import model
from plugins.manim.lecture_video.pipeline import _artifact
from plugins.manim.log import GenerationLog, activity, capture, scene_scope
from plugins.manim.plugin import ManimVideoPlugin
from plugins.settings import SettingsPlugin
from plugins.telemetry import TelemetryPlugin

USER = "u-trace"
CLASS = "lecture-trace"
SESSION = "review-session"
STAGE = "concise-director"
API_KEY = "private-key-36cf"
SOURCE = "private-input-57ab"
OUTPUT = "private-output-6bd1"


def _attrs(record):
    return {
        item.key: getattr(item.value, item.value.WhichOneof("value"))
        for item in record.attributes
    }


@pytest.fixture
def receiver():
    exports = []
    requests = []
    retry = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _body(self):
            # Bun can stream OTLP batches without a Content-Length header.
            if self.headers.get("Transfer-Encoding") != "chunked":
                return self.rfile.read(int(self.headers["Content-Length"]))
            chunks = []
            while size := int(self.rfile.readline().split(b";", 1)[0], 16):
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            self.rfile.readline()
            return b"".join(chunks)

        def do_POST(self):
            body = self._body()
            if self.path in ("/v1/traces", "/v1/metrics", "/v1/logs"):
                exports.append((self.path, body))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return

            scene = next(
                (s for s in ("C01", "C02") if f"{SOURCE}-{s}".encode() in body), None
            )
            requests.append(scene)
            if scene == "C01":
                # Keep the connection open until Bun aborts it and Manim retries.
                if requests.count(scene) == 1:
                    retry.wait(15)
                    return
                retry.set()
            content = json.dumps({"scene": scene, "value": OUTPUT})
            delta = {"role": "assistant", "content": content}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for part, finish in ((delta, None), ({}, "stop")):
                chunk = {
                    "id": "chatcmpl-trace",
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": part, "finish_reason": finish}],
                }
                if finish:
                    chunk["usage"] = {
                        "prompt_tokens": 10,
                        "completion_tokens": 4,
                        "total_tokens": 14,
                    }
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests, exports
        finally:
            retry.set()
            server.shutdown()
            thread.join()


def _signals(exports):
    spans, logs, metrics = [], [], []
    for path, body in exports:
        for secret in (API_KEY, SOURCE, OUTPUT):
            assert secret.encode() not in body
        if path == "/v1/traces":
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans:
                for scope in resource.scope_spans:
                    spans.extend(scope.spans)
        elif path == "/v1/logs":
            for resource in ExportLogsServiceRequest.FromString(body).resource_logs:
                for scope in resource.scope_logs:
                    logs.extend(scope.log_records)
        else:
            for resource in ExportMetricsServiceRequest.FromString(
                body
            ).resource_metrics:
                for scope in resource.scope_metrics:
                    metrics.extend(scope.metrics)
    return spans, logs, metrics


def _check_trace(spans, logs, blocks):
    (phase,) = (s for s in spans if s.name == "scheduler.phase")
    (step,) = (s for s in spans if s.name == "scheduler.step")
    assert phase.trace_id and not phase.parent_span_id
    assert step.parent_span_id == phase.span_id
    assert _attrs(phase)["sjtu_skipper.user_id"] == USER
    assert _attrs(phase)["sjtu_skipper.class_id"] == CLASS
    assert _attrs(phase)["sjtu_skipper.outcome"] == "success"
    assert {s.trace_id for s in spans} == {phase.trace_id}

    work = [s for s in spans if s.name == "manim.activity"]
    chats = [s for s in spans if _attrs(s).get("gen_ai.operation.name") == "chat"]
    (invoke,) = (
        s for s in spans if _attrs(s).get("gen_ai.operation.name") == "invoke_agent"
    )
    assert len(work) == len(chats) == 4
    (hit,) = (b for b in blocks if b["kind"] == "activity")
    assert (hit["scene_id"], hit["name"]) == ("C02", STAGE)
    assert hit["id"] not in {_attrs(s)["sjtu_skipper.block_id"] for s in work}
    for scene, states in (
        ("C01", [ExecutionBlockStatus.FAILED, ExecutionBlockStatus.COMPLETED]),
        ("C02", [ExecutionBlockStatus.COMPLETED]),
        (None, [ExecutionBlockStatus.COMPLETED]),
    ):
        attempts = [b for b in blocks if b["scene_id"] == scene and b["kind"] == "text"]
        assert [b["status"] for b in attempts] == states
        for number, block in enumerate(attempts, 1):
            (span,) = (
                s for s in work if _attrs(s)["sjtu_skipper.block_id"] == block["id"]
            )
            assert span.parent_span_id == step.span_id
            attrs = _attrs(span)
            assert attrs.get("sjtu_skipper.scene_id") == scene
            assert attrs["sjtu_skipper.attempt"] == number
            assert attrs["sjtu_skipper.stage"] == block["name"]
            parent = span
            if scene is None:
                assert invoke.parent_span_id == span.span_id
                assert _attrs(invoke)["gen_ai.conversation.id"] == SESSION
                parent = invoke
            (chat,) = (s for s in chats if s.parent_span_id == parent.span_id)
            tags = _attrs(chat)
            assert tags["sjtu_skipper.phase"] == "manim"
            assert tags["sjtu_skipper.stage"] == block["name"]
            assert tags["sjtu_skipper.role"] == (
                model.MANIM_ROLE if scene else model.EDITOR_ROLE
            )
            if block["status"] == ExecutionBlockStatus.FAILED:
                assert attrs["sjtu_skipper.outcome"] == "failed"
                assert tags["sjtu_skipper.outcome"] == "timeout"
                assert chat.status.code == Status.STATUS_CODE_ERROR
            else:
                assert attrs["sjtu_skipper.outcome"] == "success"
                assert json.loads(block["text"])["scene"] == scene
                assert tags["gen_ai.usage.input_tokens"] == 10
                assert tags["gen_ai.usage.output_tokens"] == 4

    (event,) = (e for e in step.events if e.name == "sjtu_skipper.task.outcome")
    (log,) = (record for record in logs if record.body.string_value == event.name)
    assert (log.trace_id, log.span_id) == (phase.trace_id, step.span_id)
    for record in (event, log):
        assert _attrs(record)["sjtu_skipper.outcome"] == "retry"
        assert _attrs(record)["sjtu_skipper.reason"] == "timeout"


def _check_metrics(metrics):
    tokens, costs, calls = Counter(), Counter(), Counter()
    lookups = {}
    # Flush and shutdown can both publish the same cumulative series.
    latest = {}
    for metric in metrics:
        data = getattr(metric, metric.WhichOneof("data"))
        for point in data.data_points:
            key = (
                metric.name,
                tuple(sorted(_attrs(point).items())),
                point.start_time_unix_nano,
            )
            if key not in latest or latest[key].time_unix_nano <= point.time_unix_nano:
                latest[key] = point
    for metric in metrics:
        data = getattr(metric, metric.WhichOneof("data"))
        for point in data.data_points:
            tags = _attrs(point)
            key = metric.name, tuple(sorted(tags.items())), point.start_time_unix_nano
            if latest.get(key) != point:
                continue
            del latest[key]
            assert not any(key.endswith("_id") for key in tags), tags
            assert "gen_ai.conversation.id" not in tags
            if metric.name == "sjtu_skipper.manim.cache.lookups":
                key = tags["sjtu_skipper.stage"], tags["sjtu_skipper.result"]
                lookups[key] = point.as_int
            if metric.name not in (
                "gen_ai.client.operation.duration",
                "gen_ai.client.token.usage",
                "sjtu_skipper.gen_ai.cost",
            ):
                continue
            assert tags["sjtu_skipper.phase"] == "manim"
            role = tags["sjtu_skipper.role"]
            assert tags["sjtu_skipper.stage"] == (
                STAGE if role == model.MANIM_ROLE else "scene-edit"
            )
            if metric.name == "gen_ai.client.operation.duration":
                calls[role, tags["sjtu_skipper.outcome"]] += point.count
            elif metric.name == "gen_ai.client.token.usage":
                tokens[role, tags["gen_ai.token.type"]] += point.sum
            else:
                costs[role] += point.as_double

    assert lookups == {(STAGE, "miss"): 2, (STAGE, "hit"): 1}
    assert calls == {
        (model.MANIM_ROLE, "timeout"): 1,
        (model.MANIM_ROLE, "success"): 2,
        (model.EDITOR_ROLE, "success"): 1,
    }
    assert tokens == {
        (model.MANIM_ROLE, "input"): 20,
        (model.MANIM_ROLE, "output"): 8,
        (model.EDITOR_ROLE, "input"): 10,
        (model.EDITOR_ROLE, "output"): 4,
    }
    cost = (10 * 2 + 4 * 4) / 1_000_000
    assert costs == pytest.approx({model.MANIM_ROLE: 2 * cost, model.EDITOR_ROLE: cost})


@pytest.mark.skipif(
    shutil.which("bun") is None, reason="Bun is required for the runtime"
)
def test_task_traces(tmp_path: Path, receiver, monkeypatch) -> None:
    endpoint, requests, exports = receiver
    config = AppConfig(
        data_dir=tmp_path,
        telemetry={
            "enabled": True,
            "endpoint": endpoint,
            "logs": True,
            "export_interval_seconds": 3600,
        },
        platform_llm={
            "provider_id": "local",
            "base_url": endpoint + "/v1",
            "api_key": API_KEY,
            "roles": {"default": "local/proof:off"},
            "models": [
                {
                    "id": "proof",
                    "input": ["text"],
                    "reasoning": False,
                    "contextWindow": 128000,
                    "maxTokens": 4096,
                    "cost": {"input": 2, "output": 4, "cacheRead": 1, "cacheWrite": 3},
                }
            ],
        },
    )
    runtime = build_runtime(
        config,
        plugins=[
            SettingsPlugin(),
            TelemetryPlugin(),
            LLMPlugin(),
            AgentPlugin(),
            ManimVideoPlugin(),
        ],
    )
    monkeypatch.setattr(model, "MANIM_REQUEST_TIMEOUT", 2)
    finished = threading.Event()
    blocks = []

    def on_update(event):
        if any(p["state"] == TaskState.COMPLETED for p in event.get("state")["phases"]):
            finished.set()

    def run(ctx: StepContext) -> None:
        llm = ctx.runtime.llm
        video = model.configured_model(llm, ctx)
        log = GenerationLog(ctx, "trace-run", ctx.runtime.bus)

        def generate(scene):
            with scene_scope(scene):
                return _artifact(
                    tmp_path / scene,
                    video,
                    STAGE,
                    {"source": f"{SOURCE}-{scene}"},
                    json.loads,
                )

        with capture(log):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = [
                    pool.submit(copy_context().run, generate, scene)
                    for scene in ("C01", "C02")
                ]
                first.result()
                assert second.result() == generate("C02")

            # The run, not session creation, determines the parent of invoke_agent.
            llm.call(
                IPCMethod.CREATE_SESSION,
                id=SESSION,
                class_id=ctx.class_id,
                role=model.EDITOR_ROLE,
            )
            try:
                with activity("scene-edit", model=True) as block:
                    result = llm.call(
                        IPCMethod.RUN, session_id=SESSION, instruction=SOURCE
                    )
                    assert not result["error"]
                    block.finish(result["final_message"])
            finally:
                llm.call(IPCMethod.CLOSE_SESSION, session_id=SESSION)
        blocks.extend(log.snapshot()["blocks"])

    try:
        runtime.start()
        runtime.central_db.upsert_canvas_user(
            "10001",
            canvas_base_url=config.canvas_base_url,
            explicit_user_id=USER,
            initial_llm=1000,
        )
        runtime.bus.on("scheduler.updated", on_update)
        runtime.scheduler.create_phase(
            CLASS,
            "manim",
            [StepGroupSpec("video", (StepSpec("generate", run),))],
            user_id=USER,
        )
        assert finished.wait(30)
        (phase,) = runtime.scheduler.snapshot(user_id=USER).phases
        assert not phase.meta.get("failed"), phase.meta
        assert not phase.meta.get("cancelled")
        ledger = runtime.quota.list_ledger(USER, bucket="llm")
        assert Counter(
            (entry["reason"], entry["delta"]) for entry in ledger if entry["delta"] < 0
        ) == {(f"llm_generate:{model.MANIM_ROLE}", -14): 2, ("agent_run", -14): 1}
        assert runtime.quota.get_balance("llm", USER) == 1000 - 3 * 14
        assert runtime.services.require("telemetry").flush()
    finally:
        # Bun exports its final metric batch when the runtime closes stdin.
        runtime.stop()

    assert Counter(requests) == {"C01": 2, "C02": 1, None: 1}
    spans, logs, metrics = _signals(exports)
    _check_trace(spans, logs, blocks)
    _check_metrics(metrics)
