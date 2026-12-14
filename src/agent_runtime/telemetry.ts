import type { AgentTelemetryConfig } from "@oh-my-pi/pi-agent-core";
import type { Api, AssistantMessage, Model } from "@oh-my-pi/pi-ai";
import * as AIError from "@oh-my-pi/pi-ai/error";
import {
  type Attributes,
  context,
  createContextKey,
  isSpanContextValid,
  logs,
  metrics,
  ROOT_CONTEXT,
  SpanKind,
  SpanStatusCode,
  TraceFlags,
  trace,
} from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import { OTLPLogExporter } from "@opentelemetry/exporter-logs-otlp-proto";
import { OTLPMetricExporter } from "@opentelemetry/exporter-metrics-otlp-proto";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { BatchLogRecordProcessor, LoggerProvider } from "@opentelemetry/sdk-logs";
import { MeterProvider, PeriodicExportingMetricReader } from "@opentelemetry/sdk-metrics";
import {
  BatchSpanProcessor,
  type ReadableSpan,
  type SpanExporter,
  TracerProvider,
} from "@opentelemetry/sdk-trace";
import type { IpcRequest, TelemetryConfig } from "./schemas";

const TASK = createContextKey("sjtu_skipper.task");
const TRACEPARENT = /^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$/;

export function withTaskContext<T>(request: IpcRequest, run: () => Promise<T>): Promise<T> {
  let parent = ROOT_CONTEXT;
  const match = typeof request.traceparent === "string" && TRACEPARENT.exec(request.traceparent);
  if (match) {
    const remote = {
      traceId: match[1],
      spanId: match[2],
      traceFlags: Number.parseInt(match[3], 16) & TraceFlags.SAMPLED,
      isRemote: true,
    };
    if (isSpanContextValid(remote)) parent = trace.setSpanContext(parent, remote);
  }
  const task = request.task;
  if (typeof task?.phase === "string" && task.phase) {
    parent = parent.setValue(TASK, {
      "sjtu_skipper.phase": task.phase,
      ...(typeof task.stage === "string" && task.stage ? { "sjtu_skipper.stage": task.stage } : {}),
    });
  }
  return context.with(parent, run);
}

function taskAttributes(): Attributes | undefined {
  return context.active().getValue(TASK) as Attributes | undefined;
}

// The SDK records exception text and some tool data even with content capture off.
const TRACE_FIELDS = new Set([
  "error.type",
  "exception.type",
  "gen_ai.operation.name",
  "gen_ai.provider.name",
  "gen_ai.request.model",
  "gen_ai.response.model",
  "gen_ai.response.id",
  "gen_ai.response.finish_reasons",
  "gen_ai.agent.id",
  "gen_ai.agent.name",
  "gen_ai.conversation.id",
  "gen_ai.tool.name",
  "gen_ai.tool.type",
  "gen_ai.tool.call.id",
  "omp.gen_ai.tool.status",
  "omp.gen_ai.cost.unavailable_reason",
  "sjtu_skipper.role",
  "sjtu_skipper.class_id",
  "sjtu_skipper.user_id",
  "sjtu_skipper.phase",
  "sjtu_skipper.stage",
  "sjtu_skipper.outcome",
]);

function traceAttributes(source: Attributes): Attributes {
  const attributes: Attributes = {};
  for (const [key, value] of Object.entries(source)) {
    if (typeof value === "number" || typeof value === "boolean" || TRACE_FIELDS.has(key))
      attributes[key] = value;
  }
  return attributes;
}

function exportSpan(span: ReadableSpan): ReadableSpan {
  // Span properties such as duration are getters. Do not spread the SDK instance.
  return {
    name: span.name,
    kind: span.kind,
    spanContext: () => span.spanContext(),
    parentSpanContext: span.parentSpanContext,
    startTime: span.startTime,
    endTime: span.endTime,
    duration: span.duration,
    ended: span.ended,
    status: { code: span.status.code },
    attributes: traceAttributes(span.attributes),
    events: span.events.map((event) => ({
      ...event,
      attributes: event.attributes && traceAttributes(event.attributes),
    })),
    links: span.links.map((link) => ({
      ...link,
      attributes: link.attributes && traceAttributes(link.attributes),
    })),
    resource: span.resource,
    instrumentationScope: span.instrumentationScope,
    droppedAttributesCount: span.droppedAttributesCount,
    droppedEventsCount: span.droppedEventsCount,
    droppedLinksCount: span.droppedLinksCount,
  };
}

function filteredExporter(exporter: SpanExporter): SpanExporter {
  return {
    export: (spans, done) => exporter.export(spans.map(exportSpan), done),
    shutdown: () => exporter.shutdown(),
    forceFlush: () => exporter.forceFlush?.() ?? Promise.resolve(),
  };
}

let traceProvider: TracerProvider | undefined;
let meterProvider: MeterProvider | undefined;
let logProvider: LoggerProvider | undefined;
let contextManager: AsyncLocalStorageContextManager | undefined;
let configuration = Promise.resolve();

async function shutdownProviders(): Promise<void> {
  const providers = [traceProvider, meterProvider, logProvider];
  traceProvider = undefined;
  meterProvider = undefined;
  logProvider = undefined;
  trace.disable();
  metrics.disable();
  logs.disable();
  await Promise.all(providers.map((provider) => provider?.shutdown()));
}

export function configureTelemetry(config: TelemetryConfig): Promise<void> {
  const applyConfiguration = async () => {
    await shutdownProviders();
    if (!config.enabled || !config.endpoint.trim()) return;
    const baseUrl = config.endpoint.trim().replace(/\/+$/, "");
    const resource = resourceFromAttributes({ "service.name": config.service_name });
    if (!contextManager && (config.traces || config.metrics || config.logs)) {
      const manager = new AsyncLocalStorageContextManager().enable();
      if (context.setGlobalContextManager(manager)) contextManager = manager;
      else manager.disable();
    }
    if (config.traces) {
      const exporter = new OTLPTraceExporter({
        url: `${baseUrl}/v1/traces`,
        headers: config.headers,
      });
      traceProvider = new TracerProvider({
        resource,
        spanProcessors: [new BatchSpanProcessor({ exporter: filteredExporter(exporter) })],
      });
      trace.setGlobalTracerProvider(traceProvider);
    }
    if (config.metrics) {
      meterProvider = new MeterProvider({
        resource,
        readers: [
          new PeriodicExportingMetricReader({
            exporter: new OTLPMetricExporter({
              url: `${baseUrl}/v1/metrics`,
              headers: config.headers,
            }),
            exportIntervalMillis: config.export_interval_ms,
          }),
        ],
      });
      metrics.setGlobalMeterProvider(meterProvider);
    }
    if (config.logs) {
      logProvider = new LoggerProvider({
        resource,
        processors: [
          new BatchLogRecordProcessor({
            exporter: new OTLPLogExporter({
              url: `${baseUrl}/v1/logs`,
              headers: config.headers,
            }),
          }),
        ],
      });
      logs.setGlobalLoggerProvider(logProvider);
    }
  };
  configuration = configuration.then(applyConfiguration, applyConfiguration);
  return configuration;
}

export async function flushTelemetry(): Promise<void> {
  await configuration;
  await Promise.all([
    traceProvider?.forceFlush(),
    meterProvider?.forceFlush(),
    logProvider?.forceFlush(),
  ]);
}

export function shutdownTelemetry(): Promise<void> {
  configuration = configuration.finally(async () => {
    try {
      await shutdownProviders();
    } finally {
      if (contextManager) {
        context.disable();
        contextManager = undefined;
      }
    }
  });
  return configuration;
}

export function hasModelPricing(model: Model<Api>): boolean {
  return [model.cost.input, model.cost.output, model.cost.cacheRead, model.cost.cacheWrite].some(
    (cost) => Number.isFinite(cost) && cost > 0,
  );
}

// Personal provider IDs contain the user ID. Only spans can identify the user.
function metricProvider(provider: string, userId?: string | null): string {
  const prefix = `u${userId}_`;
  return userId && provider.startsWith(prefix) ? provider.slice(prefix.length) : provider;
}

export enum ModelOutcome {
  SUCCESS = "success",
  ERROR = "error",
  TIMEOUT = "timeout",
  CANCELLED = "cancelled",
  LENGTH = "length",
}

export interface ModelAttempt {
  message?: AssistantMessage;
  durationMs: number;
  outcome: ModelOutcome;
}

export function modelOutcome(
  message?: AssistantMessage,
  signal?: AbortSignal,
  failure?: unknown,
): ModelOutcome {
  if (signal?.aborted)
    return signal.reason?.name === "TimeoutError" ? ModelOutcome.TIMEOUT : ModelOutcome.CANCELLED;
  if (message?.stopReason === "length") return ModelOutcome.LENGTH;
  if (message?.stopReason === "stop" || message?.stopReason === "toolUse")
    return ModelOutcome.SUCCESS;
  const error = (message ?? failure) as
    | { errorId?: number; errorStatus?: number; name?: string; code?: string; status?: number }
    | undefined;
  const status = error?.errorStatus ?? error?.status;
  if (
    AIError.is(error?.errorId, AIError.Flag.Timeout) ||
    status === 408 ||
    status === 504 ||
    error?.name === "TimeoutError" ||
    error?.code === "ETIMEDOUT" ||
    error?.code === "generation_timeout"
  )
    return ModelOutcome.TIMEOUT;
  if (
    message?.stopReason === "aborted" ||
    error?.name === "AbortError" ||
    AIError.is(error?.errorId, AIError.Flag.Abort) ||
    AIError.is(error?.errorId, AIError.Flag.UserInterrupt)
  )
    return ModelOutcome.CANCELLED;
  return ModelOutcome.ERROR;
}

interface ModelIdentity {
  role: string;
  userId?: string | null;
  provider: string;
  requestedModel: string;
}

function modelAttributes(identity: ModelIdentity, operation: string): Attributes {
  return {
    ...taskAttributes(),
    "sjtu_skipper.role": identity.role,
    "gen_ai.operation.name": operation,
    "gen_ai.provider.name": metricProvider(identity.provider, identity.userId),
    "gen_ai.request.model": identity.requestedModel,
  };
}

function recordUsage(
  attributes: Attributes,
  input: number,
  output: number,
  cacheRead: number | undefined,
  cacheWrite: number | undefined,
  costUsd: number | undefined,
): void {
  const meter = metrics.getMeter("sjtu-skipper");
  const tokens = meter.createHistogram("gen_ai.client.token.usage", { unit: "{token}" });
  for (const [tokenType, count] of [
    ["input", input],
    ["output", output],
    ["cache_read_input", cacheRead],
    ["cache_write_input", cacheWrite],
  ] as const) {
    if (count !== undefined && count > 0)
      tokens.record(count, { ...attributes, "gen_ai.token.type": tokenType });
  }
  if (costUsd !== undefined && Number.isFinite(costUsd) && costUsd > 0)
    meter.createCounter("sjtu_skipper.gen_ai.cost", { unit: "USD" }).add(costUsd, attributes);
}

function recordDuration(attributes: Attributes, attempt: ModelAttempt): number | undefined {
  const meter = metrics.getMeter("sjtu-skipper");
  const labels = { ...attributes, "sjtu_skipper.outcome": attempt.outcome };
  const { durationMs } = attempt;
  meter
    .createHistogram("gen_ai.client.operation.duration", { unit: "s" })
    .record(durationMs / 1000, labels);
  const ttft = attempt.message?.ttft;
  if (ttft === undefined || !Number.isFinite(ttft) || ttft < 0 || ttft > durationMs)
    return undefined;
  meter
    .createHistogram("gen_ai.client.operation.time_to_first_chunk", { unit: "s" })
    .record(ttft / 1000, labels);
  meter
    .createHistogram("sjtu_skipper.gen_ai.after_first_chunk.duration", { unit: "s" })
    .record((durationMs - ttft) / 1000, labels);
  return ttft / 1000;
}

// A no-op tracer can reuse a span. Track the outstanding call on the conversation instead.
export class ChatTimer {
  private started?: number;

  constructor(private readonly identity: ModelIdentity) {}

  start(): void {
    this.finish();
    this.started = performance.now();
  }

  finish(message?: AssistantMessage, signal?: AbortSignal, failure?: unknown): void {
    if (this.started === undefined) return;
    const durationMs = message?.duration ?? performance.now() - this.started;
    this.started = undefined;
    recordDuration(modelAttributes(this.identity, "chat"), {
      message,
      durationMs,
      outcome: modelOutcome(message, signal, failure),
    });
  }
}

export function createSessionTelemetry(
  options: ModelIdentity & {
    sessionId: string;
    classId: string | null;
    hasPricing: (providerId: string, modelId: string) => boolean;
    onChatStart: () => void;
  },
): AgentTelemetryConfig {
  return {
    captureMessageContent: false,
    attributes: {
      "sjtu_skipper.role": options.role,
      ...(options.classId ? { "sjtu_skipper.class_id": options.classId } : {}),
      ...(options.userId ? { "sjtu_skipper.user_id": options.userId } : {}),
    },
    resolveAttributes: taskAttributes,
    normalizeProvider: (provider) => provider && metricProvider(provider, options.userId),
    agent: { id: options.sessionId, name: options.role },
    conversationId: options.sessionId,
    onSpanStart: ({ kind }) => {
      if (kind === "chat") options.onChatStart();
    },
    costEstimator: (input) =>
      options.hasPricing(input.providerId ?? input.provider, input.modelId ?? input.model)
        ? { usd: input.usageCost.total }
        : { unavailable: "model_price_unavailable" },
    onChatUsage: ({ operation, usage, cost }) => {
      recordUsage(
        modelAttributes(options, operation),
        usage.inputTokens,
        usage.outputTokens,
        usage.cachedInputTokens,
        usage.cacheWriteTokens,
        cost && "usd" in cost ? cost.usd : undefined,
      );
    },
  };
}

export function recordModelCall(
  options: ModelIdentity &
    ModelAttempt & {
      operation: string;
      classId: string | null;
      priced: boolean;
    },
): void {
  const { message, outcome } = options;
  const base = modelAttributes(options, options.operation);
  const endTime = Date.now();
  const firstChunk = recordDuration(base, options);
  const span = trace
    .getTracer("sjtu-skipper")
    .startSpan(`${options.operation} ${options.requestedModel}`, {
      kind: SpanKind.CLIENT,
      startTime: endTime - options.durationMs,
      attributes: {
        ...base,
        "sjtu_skipper.outcome": outcome,
        ...(options.classId ? { "sjtu_skipper.class_id": options.classId } : {}),
        ...(options.userId ? { "sjtu_skipper.user_id": options.userId } : {}),
      },
    });
  if (message) {
    const { usage } = message;
    const input = usage.input + usage.cacheRead + usage.cacheWrite;
    const cost = options.priced ? usage.cost.total : undefined;
    recordUsage(base, input, usage.output, usage.cacheRead, usage.cacheWrite, cost);
    span.setAttributes({
      "gen_ai.response.model": message.model,
      "gen_ai.response.finish_reasons": [message.stopReason],
      "gen_ai.usage.input_tokens": input,
      "gen_ai.usage.output_tokens": usage.output,
    });
    if (firstChunk !== undefined)
      span.setAttribute("gen_ai.response.time_to_first_chunk", firstChunk);
    if (usage.cacheRead > 0)
      span.setAttribute("gen_ai.usage.cache_read.input_tokens", usage.cacheRead);
    if (usage.cacheWrite > 0)
      span.setAttribute("gen_ai.usage.cache_creation.input_tokens", usage.cacheWrite);
    if (cost !== undefined && Number.isFinite(cost) && cost > 0)
      span.setAttribute("sjtu_skipper.cost.estimated_usd", cost);
  }
  if (outcome === ModelOutcome.ERROR || outcome === ModelOutcome.TIMEOUT) {
    span.setAttribute("error.type", outcome);
    span.setStatus({ code: SpanStatusCode.ERROR });
  }
  span.end(endTime);
}
