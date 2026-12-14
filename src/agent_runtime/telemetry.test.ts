import { expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import type { AssistantMessage } from "@oh-my-pi/pi-ai";
import { context, metrics, SpanKind, SpanStatusCode, trace } from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import {
  AggregationTemporality,
  DataPointType,
  InMemoryMetricExporter,
  MeterProvider,
  PeriodicExportingMetricReader,
} from "@opentelemetry/sdk-metrics";
import {
  InMemorySpanExporter,
  SimpleSpanProcessor,
  TracerProvider,
} from "@opentelemetry/sdk-trace";
import { Runtime } from "./runtime";
import {
  AgentRole,
  IpcMethod,
  type IpcRequest,
  type RoleDefinition,
  RuntimeEvent,
} from "./schemas";
import {
  ChatTimer,
  configureTelemetry,
  flushTelemetry,
  ModelOutcome,
  modelOutcome,
  recordModelCall,
  shutdownTelemetry,
  withTaskContext,
} from "./telemetry";

const roles: RoleDefinition[] = [
  { id: "default", title: "Default", input: ["text"] },
  { id: "compaction", title: "Compaction", input: ["text"] },
  { id: "note_writer", title: "Writer", input: ["text"] },
  { id: "board_recognition", title: "Board", input: ["text", "image"] },
];

function sampleMessage(overrides: Partial<AssistantMessage> = {}): AssistantMessage {
  return {
    role: "assistant",
    content: [{ type: "text", text: "Result" }],
    api: "openai-completions",
    provider: "local",
    model: "proof",
    usage: {
      input: 76,
      output: 8,
      cacheRead: 20,
      cacheWrite: 4,
      totalTokens: 108,
      cost: {
        input: 0.000152,
        output: 0.000032,
        cacheRead: 0.00002,
        cacheWrite: 0.000012,
        total: 0.000216,
      },
    },
    stopReason: "stop",
    timestamp: Date.now(),
    ...overrides,
  };
}

const DURATION = "gen_ai.client.operation.duration";
const FIRST = "gen_ai.client.operation.time_to_first_chunk";
const AFTER = "sjtu_skipper.gen_ai.after_first_chunk.duration";
const TOKENS = "gen_ai.client.token.usage";
const COST = "sjtu_skipper.gen_ai.cost";
const MODEL = { role: "default", provider: "local", requestedModel: "proof" };
const CALL = { ...MODEL, operation: "chat", classId: null, priced: true };

function request(id: string, stage: string, traceparent?: string): IpcRequest {
  return { id, method: IpcMethod.PING, params: {}, traceparent, task: { phase: "manim", stage } };
}

function setupProviders() {
  const spanExporter = new InMemorySpanExporter();
  const tracerProvider = new TracerProvider({
    spanProcessors: [new SimpleSpanProcessor({ exporter: spanExporter })],
  });
  const metricExporter = new InMemoryMetricExporter(AggregationTemporality.CUMULATIVE);
  const metricReader = new PeriodicExportingMetricReader({
    exporter: metricExporter,
    exportIntervalMillis: 60_000,
  });
  const meterProvider = new MeterProvider({ readers: [metricReader] });
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
  trace.setGlobalTracerProvider(tracerProvider);
  metrics.setGlobalMeterProvider(meterProvider);
  return {
    spanExporter,
    metrics() {
      return metricExporter
        .getMetrics()
        .flatMap((batch) => batch.scopeMetrics)
        .flatMap((scope) => scope.metrics);
    },
    points(name: string) {
      const metric = this.metrics().find((entry) => entry.descriptor.name === name);
      return metric?.dataPointType === DataPointType.HISTOGRAM ? metric.dataPoints : [];
    },
    async flush() {
      await tracerProvider.forceFlush();
      await metricReader.forceFlush();
    },
    async teardown() {
      context.disable();
      trace.disable();
      metrics.disable();
      await tracerProvider.shutdown();
      await meterProvider.shutdown();
    },
  };
}

test("recordModelCall emits GenAI span and metrics for priced call", async () => {
  const otel = setupProviders();
  try {
    recordModelCall({
      operation: "chat",
      role: "board_recognition",
      classId: "lecture-1",
      userId: "alice",
      requestedModel: "proof",
      provider: "ualice_local",
      outcome: ModelOutcome.SUCCESS,
      message: sampleMessage({ provider: "ualice_local", ttft: 50 }),
      durationMs: 250,
      priced: true,
    });
    await otel.flush();

    const [span] = otel.spanExporter.getFinishedSpans();
    expect(span.name).toBe("chat proof");
    expect(span.kind).toBe(SpanKind.CLIENT);
    expect(span.attributes).toMatchObject({
      "gen_ai.operation.name": "chat",
      "gen_ai.provider.name": "local",
      "gen_ai.request.model": "proof",
      "gen_ai.response.model": "proof",
      "gen_ai.response.finish_reasons": ["stop"],
      "gen_ai.usage.input_tokens": 100,
      "gen_ai.response.time_to_first_chunk": 0.05,
      "gen_ai.usage.output_tokens": 8,
      "gen_ai.usage.cache_read.input_tokens": 20,
      "gen_ai.usage.cache_creation.input_tokens": 4,
      "sjtu_skipper.role": "board_recognition",
      "sjtu_skipper.class_id": "lecture-1",
      "sjtu_skipper.user_id": "alice",
      "sjtu_skipper.cost.estimated_usd": 0.000216,
    });

    const exported = otel.metrics();
    expect(exported.find((metric) => metric.descriptor.name === COST)?.dataPoints[0].value).toBe(
      0.000216,
    );
    expect(
      Object.fromEntries(
        otel
          .points(TOKENS)
          .map(({ attributes, value }) => [attributes["gen_ai.token.type"], value.sum]),
      ),
    ).toEqual({ input: 100, output: 8, cache_read_input: 20, cache_write_input: 4 });
    for (const [name, sum] of [
      [DURATION, 0.25],
      [FIRST, 0.05],
      [AFTER, 0.2],
    ] as const) {
      expect(otel.points(name)).toMatchObject([
        {
          attributes: { "sjtu_skipper.outcome": "success" },
          value: { count: 1, sum },
        },
      ]);
    }
    for (const metric of exported) {
      for (const point of metric.dataPoints) {
        expect(point.attributes["sjtu_skipper.user_id"]).toBeUndefined();
        expect(point.attributes["sjtu_skipper.class_id"]).toBeUndefined();
        expect(point.attributes["gen_ai.provider.name"]).toBe("local");
      }
    }
  } finally {
    await otel.teardown();
  }
});

test("recordModelCall omits cost when unpriced and records error status", async () => {
  const otel = setupProviders();
  try {
    recordModelCall({
      operation: "chat",
      role: "default",
      classId: null,
      requestedModel: "proof",
      provider: "local",
      outcome: ModelOutcome.ERROR,
      message: sampleMessage({ stopReason: "error", errorMessage: "rate limited" }),
      durationMs: 100,
      priced: false,
    });
    await otel.flush();

    const [span] = otel.spanExporter.getFinishedSpans();
    expect(span.status).toEqual({ code: SpanStatusCode.ERROR });
    expect(span.attributes["error.type"]).toBe("error");
    expect(span.attributes["sjtu_skipper.class_id"]).toBeUndefined();
    expect(span.attributes["sjtu_skipper.cost.estimated_usd"]).toBeUndefined();

    expect(otel.metrics().map((metric) => metric.descriptor.name)).not.toContain(COST);
    expect(otel.points(FIRST)).toEqual([]);
    expect(otel.points(AFTER)).toEqual([]);
  } finally {
    await otel.teardown();
  }
});

test("concurrent requests isolate parents and task labels", async () => {
  const otel = setupProviders();
  const first = Promise.withResolvers<void>();
  const traceA = "a".repeat(32);
  const traceB = "b".repeat(32);
  const parent = "1".repeat(16);
  const call = () =>
    recordModelCall({
      ...CALL,
      message: sampleMessage(),
      durationMs: 10,
      outcome: ModelOutcome.SUCCESS,
    });
  try {
    await Promise.all([
      withTaskContext(request("1", "visual-review", `00-${traceA}-${parent}-03`), async () => {
        await first.promise;
        call();
      }),
      withTaskContext(request("2", "manim-generation", `00-${traceB}-${parent}-01`), async () => {
        await Promise.resolve();
        call();
        first.resolve();
      }),
    ]);
    await otel.flush();
    const spans = otel.spanExporter.getFinishedSpans();
    expect(spans).toHaveLength(2);
    for (const [stage, traceId] of [
      ["visual-review", traceA],
      ["manim-generation", traceB],
    ]) {
      const span = spans.find((item) => item.attributes["sjtu_skipper.stage"] === stage);
      expect(span?.spanContext().traceId).toBe(traceId);
      expect(span?.parentSpanContext).toMatchObject({
        traceId,
        spanId: parent,
        isRemote: true,
        traceFlags: 1,
      });
      expect(
        otel.points(DURATION).find(({ attributes }) => attributes["sjtu_skipper.stage"] === stage),
      ).toMatchObject({ attributes: { "sjtu_skipper.phase": "manim" }, value: { count: 1 } });
    }
  } finally {
    await otel.teardown();
  }
});

test("invalid or absent parents start independent traces", async () => {
  const otel = setupProviders();
  const traceId = "c".repeat(32);
  const parent = "3".repeat(16);
  try {
    await withTaskContext(request("outer", "outer", `00-${traceId}-${parent}-01`), async () => {
      for (const traceparent of [
        undefined,
        "invalid",
        `00-${"0".repeat(32)}-${parent}-01`,
        `00-${traceId}-${"0".repeat(16)}-01`,
        `01-${traceId}-${parent}-01`,
      ]) {
        await withTaskContext(
          { id: "nested", method: IpcMethod.PING, params: {}, traceparent },
          async () => {
            recordModelCall({ ...CALL, durationMs: 11, outcome: ModelOutcome.ERROR });
          },
        );
      }
      await withTaskContext(
        request("unsampled", "inner", `00-${traceId}-${parent}-00`),
        async () => {
          expect(trace.getActiveSpan()?.spanContext()).toMatchObject({ traceId, traceFlags: 0 });
        },
      );
      expect(trace.getActiveSpan()?.spanContext().traceId).toBe(traceId);
    });
    await otel.flush();
    const spans = otel.spanExporter.getFinishedSpans();
    expect(spans).toHaveLength(5);
    for (const span of spans) {
      expect(span.parentSpanContext).toBeUndefined();
      expect(span.attributes["sjtu_skipper.phase"]).toBeUndefined();
      expect(span.attributes["gen_ai.response.model"]).toBeUndefined();
    }
    expect(otel.metrics().map(({ descriptor }) => descriptor.name)).toEqual([DURATION]);
  } finally {
    await otel.teardown();
  }
});

test("chat timers settle once without synthetic turns or invalid chunk timing", async () => {
  const otel = setupProviders();
  try {
    const timer = new ChatTimer(MODEL);
    timer.finish(sampleMessage());
    for (const ttft of [-1, 251, Number.NaN, undefined]) {
      timer.start();
      timer.finish(sampleMessage({ duration: 250, ttft, stopReason: "toolUse" }));
      timer.finish();
    }
    timer.start();
    timer.finish(sampleMessage({ duration: 250, ttft: 50, stopReason: "length" }));
    for (const signal of [
      AbortSignal.abort(),
      AbortSignal.abort(new DOMException("", "TimeoutError")),
      undefined,
    ]) {
      timer.start();
      timer.finish(undefined, signal);
      timer.finish();
    }
    await otel.flush();
    const outcomes = Object.fromEntries(
      otel
        .points(DURATION)
        .map(({ attributes, value }) => [attributes["sjtu_skipper.outcome"], value.count]),
    );
    expect(outcomes).toEqual({ success: 4, length: 1, cancelled: 1, timeout: 1, error: 1 });
    expect(otel.points(FIRST)).toMatchObject([{ value: { count: 1, sum: 0.05 } }]);
    expect(otel.points(AFTER)).toMatchObject([{ value: { count: 1, sum: 0.2 } }]);
    expect(otel.points(TOKENS)).toEqual([]);
  } finally {
    await otel.teardown();
  }
});

test("structured failures distinguish timeout, cancellation and service errors", async () => {
  const otel = setupProviders();
  try {
    for (const [signal, error] of [
      [AbortSignal.abort(), undefined],
      [AbortSignal.abort(new DOMException("", "TimeoutError")), undefined],
      [undefined, { status: 503 }],
    ] as const) {
      recordModelCall({
        ...CALL,
        durationMs: 25,
        outcome: modelOutcome(undefined, signal, error),
      });
    }
    await otel.flush();
    const durations = otel.points(DURATION);
    expect(durations.map(({ attributes }) => attributes["sjtu_skipper.outcome"]).sort()).toEqual([
      "cancelled",
      "error",
      "timeout",
    ]);
    for (const { attributes, value } of durations) {
      expect(attributes["gen_ai.provider.name"]).toBe(MODEL.provider);
      expect(value.count).toBe(1);
    }
    expect(otel.metrics().map(({ descriptor }) => descriptor.name)).toEqual([DURATION]);
    const spans = otel.spanExporter.getFinishedSpans();
    expect(spans).toHaveLength(3);
    for (const span of spans) {
      expect(span.attributes["gen_ai.usage.input_tokens"]).toBeUndefined();
      expect(span.attributes["gen_ai.response.finish_reasons"]).toBeUndefined();
      const outcome = span.attributes["sjtu_skipper.outcome"];
      if (outcome === "cancelled") expect(span.status.code).toBe(SpanStatusCode.UNSET);
      else expect(span.attributes["error.type"]).toBe(outcome);
    }
    const error = sampleMessage({ stopReason: "error", errorMessage: "timeout" });
    expect(modelOutcome(error)).toBe(ModelOutcome.ERROR);
    expect(modelOutcome({ ...error, errorStatus: 504 })).toBe(ModelOutcome.TIMEOUT);
    expect(modelOutcome({ ...error, stopReason: "aborted" })).toBe(ModelOutcome.CANCELLED);
  } finally {
    await otel.teardown();
  }
});

test("runtime attributes generation, reused agent turns and compaction", async () => {
  const otel = setupProviders();
  const usage = {
    prompt_tokens: 100,
    completion_tokens: 8,
    prompt_tokens_details: { cached_tokens: 20, cache_write_tokens: 4 },
  };
  const sseBody = `data: ${JSON.stringify({
    id: "proof",
    usage,
    choices: [{ index: 0, delta: { role: "assistant", content: "Result" }, finish_reason: null }],
  })}\n\ndata: ${JSON.stringify({
    id: "proof",
    choices: [{ index: 0, delta: {}, finish_reason: "stop" }],
  })}\n\ndata: [DONE]\n\n`;
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch: () => new Response(sseBody, { headers: { "Content-Type": "text/event-stream" } }),
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-otel-"));
  const runtime = new Runtime(root, undefined, undefined, roles);
  try {
    const roleMap = Object.fromEntries(
      roles.map(({ id }) => [id, id === AgentRole.DEFAULT ? "local/proof:off" : "@default"]),
    );
    await runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: JSON.stringify({
          providers: {
            local: {
              api: "openai-completions",
              auth: "none",
              baseUrl: `http://127.0.0.1:${server.port}/v1`,
              models: [
                {
                  id: "proof",
                  reasoning: false,
                  compat: { supportsDeveloperRole: false },
                  input: ["text", "image"],
                  contextWindow: 128000,
                  maxTokens: 4096,
                  cost: { input: 2, output: 4, cacheRead: 1, cacheWrite: 3 },
                },
              ],
            },
          },
        }),
        roles: Bun.YAML.stringify(roleMap),
      },
      () => {},
    );

    // Interrupt delivery before events.result() supplies a final message.
    const interrupted = new Error();
    await withTaskContext(request("interrupted", "format-repair"), async () => {
      const pending = runtime.dispatch(
        IpcMethod.GENERATE,
        { class_id: "lecture-1", messages: [{ role: "user", content: "input-0cf9" }] },
        (name) => {
          if (name === RuntimeEvent.LLM_DELTA) throw interrupted;
        },
      );
      await expect(pending).rejects.toBe(interrupted);
    });
    await withTaskContext(request("g", "visual-review"), () =>
      runtime.dispatch(
        IpcMethod.GENERATE,
        {
          class_id: "lecture-1",
          role: "board_recognition",
          messages: [{ role: "user", content: "Read board" }],
        },
        () => {},
      ),
    );

    const session = {
      id: "otel-session",
      class_id: "lecture-1",
      role: "note_writer",
      compaction: { "compaction.keepRecentTokens": 16, "compaction.methodOrder": ["soft"] },
    };
    await withTaskContext(request("create", "creation"), () =>
      runtime.dispatch(IpcMethod.CREATE_SESSION, session, () => {}),
    );
    const runs = ["a", "b"];
    for (const stage of runs) {
      await withTaskContext(
        request(stage, stage, `00-${stage.repeat(32)}-${stage.repeat(16)}-01`),
        () =>
          runtime.dispatch(
            IpcMethod.RUN,
            { session_id: session.id, instruction: "Explain this example. ".repeat(8) },
            () => {},
          ),
      );
    }
    await withTaskContext(request("compact", "summary"), () =>
      runtime.dispatch(IpcMethod.COMPACT, { session_id: session.id }, () => {}),
    );
    await otel.flush();

    const spans = otel.spanExporter.getFinishedSpans();
    const failures = spans.filter(
      (span) => span.attributes["sjtu_skipper.stage"] === "format-repair",
    );
    expect(failures).toHaveLength(1);
    expect(failures[0].status.code).toBe(SpanStatusCode.ERROR);
    expect(failures[0].attributes["gen_ai.response.model"]).toBeUndefined();
    const failedMetrics = otel
      .metrics()
      .filter((metric) =>
        metric.dataPoints.some(
          ({ attributes }) => attributes["sjtu_skipper.stage"] === "format-repair",
        ),
      );
    expect(failedMetrics.map(({ descriptor }) => descriptor.name)).toEqual([DURATION]);
    expect(
      otel
        .points(DURATION)
        .filter(({ attributes }) => attributes["sjtu_skipper.stage"] === "format-repair"),
    ).toMatchObject([
      {
        attributes: { "sjtu_skipper.outcome": "error", "gen_ai.provider.name": "local" },
        value: { count: 1 },
      },
    ]);
    for (const stage of runs) {
      const turn = spans.filter((span) => span.attributes["sjtu_skipper.stage"] === stage);
      const invoke = turn.find(
        (span) => span.attributes["gen_ai.operation.name"] === "invoke_agent",
      );
      expect(invoke?.parentSpanContext?.spanId).toBe(stage.repeat(16));
      const chats = turn.filter((span) => span.attributes["gen_ai.operation.name"] === "chat");
      expect(chats).toHaveLength(1);
      expect(chats[0].spanContext().traceId).toBe(stage.repeat(32));
      expect(chats[0].parentSpanContext?.spanId).toBe(invoke?.spanContext().spanId);
    }
    for (const stage of [...runs, "visual-review", "summary"]) {
      const points = otel
        .points(DURATION)
        .filter(({ attributes }) => attributes["sjtu_skipper.stage"] === stage);
      const inputs = otel
        .points(TOKENS)
        .filter(
          ({ attributes }) =>
            attributes["sjtu_skipper.stage"] === stage &&
            attributes["gen_ai.token.type"] === "input",
        );
      const calls =
        stage === "summary"
          ? spans.filter((span) => span.attributes["sjtu_skipper.role"] === "compaction").length
          : 1;
      expect(points).toMatchObject([
        { attributes: { "sjtu_skipper.outcome": "success" }, value: { count: calls } },
      ]);
      expect(inputs).toMatchObject([{ value: { count: calls, sum: calls * 100 } }]);
    }
    for (const metric of otel.metrics()) {
      for (const { attributes } of metric.dataPoints) {
        expect(attributes["sjtu_skipper.class_id"]).toBeUndefined();
        expect(attributes["sjtu_skipper.user_id"]).toBeUndefined();
        expect(attributes["sjtu_skipper.phase"]).toBe("manim");
      }
    }
    const rolesSeen = new Set(spans.map((span) => span.attributes["sjtu_skipper.role"]));
    expect(rolesSeen.has("board_recognition")).toBe(true);
    expect(rolesSeen.has("note_writer")).toBe(true);
    expect(rolesSeen.has("compaction")).toBe(true);
    expect(
      spans
        .filter((span) => span.attributes["sjtu_skipper.role"])
        .every((span) => span.attributes["sjtu_skipper.class_id"] === "lecture-1"),
    ).toBe(true);
  } finally {
    await runtime.close();
    server.stop(true);
    await rm(root, { recursive: true, force: true });
    await otel.teardown();
  }
});

test("configureTelemetry exports OTLP traces and metrics and disables cleanly", async () => {
  const received: { path: string; auth: string | null; body: Buffer }[] = [];
  const collector = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      const body = await request.arrayBuffer();
      received.push({
        path: new URL(request.url).pathname,
        auth: request.headers.get("authorization"),
        body: Buffer.from(body),
      });
      return new Response(null, { status: 200 });
    },
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-otel-cfg-"));
  const runtime = new Runtime(root, undefined, undefined, roles);
  try {
    const config = {
      enabled: true,
      endpoint: `http://127.0.0.1:${collector.port}`,
      service_name: "sjtu-skipper-test",
      headers: { Authorization: "Bearer test-token" },
      traces: true,
      metrics: true,
      logs: false,
      export_interval_ms: 60_000,
    };
    await runtime.dispatch(IpcMethod.TELEMETRY_CONFIGURE, { ...config, traces: false }, () => {});
    await withTaskContext(request("metrics", "metric-only-stage"), async () => {
      await Promise.resolve();
      recordModelCall({
        ...CALL,
        message: sampleMessage(),
        durationMs: 10,
        outcome: ModelOutcome.SUCCESS,
      });
    });
    await flushTelemetry();
    expect(received.some(({ body }) => body.includes("metric-only-stage"))).toBe(true);
    expect(received.every(({ path }) => path === "/v1/metrics")).toBe(true);
    await configureTelemetry(config);
    received.length = 0;
    const input = "input-7ae2c9";
    const output = "output-f294ad";
    const failure = "error-2f08b2";
    const sdk = trace.getTracer("sdk").startSpan("chat proof", {
      attributes: {
        "gen_ai.input.messages": input,
        "omp.gen_ai.response.text": output,
        "gen_ai.tool.call.arguments": input,
        "gen_ai.tool.call.result": output,
        "omp.gen_ai.tool.call.intent": input,
        "omp.gen_ai.gateway.endpoint": input,
        "error.type": "ProbeFailure",
      },
    });
    sdk.recordException(new Error(failure));
    sdk.setStatus({ code: SpanStatusCode.ERROR, message: failure });
    sdk.end();
    const message = sampleMessage({
      content: [{ type: "text", text: output }],
      stopReason: "error",
      errorMessage: failure,
    });
    recordModelCall({ ...CALL, message, durationMs: 120, outcome: modelOutcome(message) });
    await flushTelemetry();

    const paths = new Set(received.map((entry) => entry.path));
    expect(paths.has("/v1/traces")).toBe(true);
    expect(paths.has("/v1/metrics")).toBe(true);
    expect(
      received.every((entry) => entry.auth === "Bearer test-token" && entry.body.length > 0),
    ).toBe(true);

    expect(received.some(({ body }) => body.includes("ProbeFailure"))).toBe(true);
    for (const { body } of received) {
      for (const secret of [input, output, failure]) expect(body.includes(secret)).toBe(false);
    }
    await configureTelemetry({
      enabled: false,
      endpoint: "",
      service_name: "sjtu-skipper-test",
      headers: {},
      traces: false,
      metrics: false,
      logs: false,
      export_interval_ms: 60_000,
    });
    const afterDisable = received.length;
    recordModelCall({
      ...CALL,
      message: sampleMessage(),
      durationMs: 50,
      outcome: ModelOutcome.SUCCESS,
    });
    await flushTelemetry();
    expect(received.length).toBe(afterDisable);
  } finally {
    await runtime.close();
    await shutdownTelemetry();
    collector.stop(true);
    await rm(root, { recursive: true, force: true });
  }
});
