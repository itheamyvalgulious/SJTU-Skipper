import { expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import type { AssistantMessage } from "@oh-my-pi/pi-ai";
import { metrics, SpanKind, SpanStatusCode, trace } from "@opentelemetry/api";
import {
  AggregationTemporality,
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
import { AgentRole, IpcMethod, type RoleDefinition } from "./schemas";
import {
  configureTelemetry,
  flushTelemetry,
  recordModelCall,
  shutdownTelemetry,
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
  trace.setGlobalTracerProvider(tracerProvider);
  metrics.setGlobalMeterProvider(meterProvider);
  return {
    spanExporter,
    metricExporter,
    async flush() {
      await tracerProvider.forceFlush();
      await metricReader.forceFlush();
    },
    async teardown() {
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
      message: sampleMessage({ provider: "ualice_local" }),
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
      "gen_ai.usage.input_tokens": 76,
      "gen_ai.usage.output_tokens": 8,
      "gen_ai.usage.cache_read.input_tokens": 20,
      "gen_ai.usage.cache_creation.input_tokens": 4,
      "sjtu_skipper.role": "board_recognition",
      "sjtu_skipper.class_id": "lecture-1",
      "sjtu_skipper.user_id": "alice",
      "sjtu_skipper.cost.estimated_usd": 0.000216,
    });

    const exported = otel.metricExporter
      .getMetrics()
      .flatMap((batch) => batch.scopeMetrics)
      .flatMap((scope) => scope.metrics);
    const byName = new Map(exported.map((metric) => [metric.descriptor.name, metric]));
    expect(byName.has("gen_ai.client.token.usage")).toBe(true);
    expect(byName.has("gen_ai.client.operation.duration")).toBe(true);
    expect(byName.has("sjtu_skipper.gen_ai.cost")).toBe(true);
    for (const metric of exported) {
      for (const point of metric.dataPoints) {
        expect(point.attributes["sjtu_skipper.user_id"]).toBeUndefined();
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
      message: sampleMessage({ stopReason: "error", errorMessage: "rate limited" }),
      durationMs: 100,
      priced: false,
    });
    await otel.flush();

    const [span] = otel.spanExporter.getFinishedSpans();
    expect(span.status.code).toBe(SpanStatusCode.ERROR);
    expect(span.attributes["sjtu_skipper.class_id"]).toBeUndefined();
    expect(span.attributes["sjtu_skipper.cost.estimated_usd"]).toBeUndefined();

    const metricNames = otel.metricExporter
      .getMetrics()
      .flatMap((batch) => batch.scopeMetrics)
      .flatMap((scope) => scope.metrics)
      .map((metric) => metric.descriptor.name);
    expect(metricNames).not.toContain("sjtu_skipper.gen_ai.cost");
  } finally {
    await otel.teardown();
  }
});

test("runtime emits OpenTelemetry spans for generate, agent runs, and compaction", async () => {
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

    await runtime.dispatch(
      IpcMethod.GENERATE,
      {
        class_id: "lecture-1",
        role: "board_recognition",
        messages: [{ role: "user", content: "Read board" }],
      },
      () => {},
    );

    const session = {
      id: "otel-session",
      class_id: "lecture-1",
      role: "note_writer",
      compaction: { "compaction.keepRecentTokens": 16, "compaction.methodOrder": ["soft"] },
    };
    await runtime.dispatch(IpcMethod.CREATE_SESSION, session, () => {});
    await runtime.dispatch(
      IpcMethod.RUN,
      { session_id: session.id, instruction: "Explain this example. ".repeat(8) },
      () => {},
    );
    await runtime.dispatch(IpcMethod.COMPACT, { session_id: session.id }, () => {});
    await otel.flush();

    const spans = otel.spanExporter.getFinishedSpans();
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
  const received: { path: string; auth: string | null; size: number }[] = [];
  const collector = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      const body = await request.arrayBuffer();
      received.push({
        path: new URL(request.url).pathname,
        auth: request.headers.get("authorization"),
        size: body.byteLength,
      });
      return new Response(null, { status: 200 });
    },
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-otel-cfg-"));
  const runtime = new Runtime(root, undefined, undefined, roles);
  try {
    await runtime.dispatch(
      IpcMethod.TELEMETRY_CONFIGURE,
      {
        enabled: true,
        endpoint: `http://127.0.0.1:${collector.port}`,
        service_name: "sjtu-skipper-test",
        headers: { Authorization: "Bearer test-token" },
        traces: true,
        metrics: true,
        logs: false,
        export_interval_ms: 60_000,
      },
      () => {},
    );
    recordModelCall({
      operation: "chat",
      role: "default",
      classId: "lecture-9",
      requestedModel: "proof",
      message: sampleMessage(),
      durationMs: 120,
      priced: true,
    });
    await flushTelemetry();

    const paths = new Set(received.map((entry) => entry.path));
    expect(paths.has("/v1/traces")).toBe(true);
    expect(paths.has("/v1/metrics")).toBe(true);
    expect(received.every((entry) => entry.auth === "Bearer test-token" && entry.size > 0)).toBe(
      true,
    );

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
      operation: "chat",
      role: "default",
      classId: "lecture-9",
      requestedModel: "proof",
      message: sampleMessage(),
      durationMs: 50,
      priced: true,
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
