import type { AgentTelemetryConfig } from "@oh-my-pi/pi-agent-core";
import type { Api, AssistantMessage, Model } from "@oh-my-pi/pi-ai";
import { context, logs, metrics, SpanKind, SpanStatusCode, trace } from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import { OTLPLogExporter } from "@opentelemetry/exporter-logs-otlp-proto";
import { OTLPMetricExporter } from "@opentelemetry/exporter-metrics-otlp-proto";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { BatchLogRecordProcessor, LoggerProvider } from "@opentelemetry/sdk-logs";
import { MeterProvider, PeriodicExportingMetricReader } from "@opentelemetry/sdk-metrics";
import { BatchSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";
import type { TelemetryConfig } from "./schemas";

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
    if (config.traces) {
      traceProvider = new TracerProvider({
        resource,
        spanProcessors: [
          new BatchSpanProcessor({
            exporter: new OTLPTraceExporter({
              url: `${baseUrl}/v1/traces`,
              headers: config.headers,
            }),
          }),
        ],
      });
      trace.setGlobalTracerProvider(traceProvider);
      if (!contextManager) {
        contextManager = new AsyncLocalStorageContextManager().enable();
        context.setGlobalContextManager(contextManager);
      }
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

export function createSessionTelemetry(options: {
  sessionId: string;
  role: string;
  classId: string | null;
  userId?: string | null;
  hasPricing: (providerId: string, modelId: string) => boolean;
}): AgentTelemetryConfig {
  const metricBaseAttributes = {
    "sjtu_skipper.role": options.role,
    ...(options.classId ? { "sjtu_skipper.class_id": options.classId } : {}),
  };
  const spanAttributes = {
    ...metricBaseAttributes,
    ...(options.userId ? { "sjtu_skipper.user_id": options.userId } : {}),
  };
  return {
    captureMessageContent: false,
    attributes: spanAttributes,
    agent: { id: options.sessionId, name: options.role },
    conversationId: options.sessionId,
    costEstimator: (input) =>
      options.hasPricing(input.providerId ?? input.provider, input.modelId ?? input.model)
        ? { usd: input.usageCost.total }
        : { unavailable: "model_price_unavailable" },
    onChatUsage: (event) => {
      const meter = metrics.getMeter("sjtu-skipper");
      const metricAttributes = {
        ...metricBaseAttributes,
        "gen_ai.operation.name": event.operation,
        "gen_ai.provider.name": event.provider && metricProvider(event.provider, options.userId),
        "gen_ai.request.model": event.model,
      };
      const tokens = meter.createHistogram("gen_ai.client.token.usage", { unit: "{token}" });
      for (const [tokenType, count] of [
        ["input", event.usage.inputTokens],
        ["output", event.usage.outputTokens],
        ["cache_read_input", event.usage.cachedInputTokens],
        ["cache_write_input", event.usage.cacheWriteTokens],
      ] as const) {
        if (count !== undefined && count > 0)
          tokens.record(count, { ...metricAttributes, "gen_ai.token.type": tokenType });
      }
      if (event.cost && "usd" in event.cost) {
        meter
          .createCounter("sjtu_skipper.gen_ai.cost", { unit: "USD" })
          .add(event.cost.usd, metricAttributes);
      }
    },
  };
}

export function recordModelCall(options: {
  operation: string;
  role: string;
  classId: string | null;
  userId?: string | null;
  requestedModel: string;
  message: AssistantMessage;
  durationMs: number;
  priced: boolean;
}): void {
  const tracer = trace.getTracer("sjtu-skipper");
  const meter = metrics.getMeter("sjtu-skipper");
  const { message } = options;
  const baseAttrs = {
    "gen_ai.operation.name": options.operation,
    "gen_ai.provider.name": metricProvider(message.provider, options.userId),
    "gen_ai.request.model": options.requestedModel,
    "sjtu_skipper.role": options.role,
    ...(options.classId !== null ? { "sjtu_skipper.class_id": options.classId } : {}),
  };
  const costUsd =
    options.priced && Number.isFinite(message.usage.cost.total) && message.usage.cost.total > 0
      ? message.usage.cost.total
      : undefined;
  const endTime = Date.now();
  const span = tracer.startSpan(`${options.operation} ${options.requestedModel}`, {
    kind: SpanKind.CLIENT,
    startTime: endTime - options.durationMs,
    attributes: {
      ...baseAttrs,
      ...(options.userId ? { "sjtu_skipper.user_id": options.userId } : {}),
      "gen_ai.response.model": message.model,
      "gen_ai.response.finish_reasons": [message.stopReason],
      "gen_ai.usage.input_tokens": message.usage.input,
      "gen_ai.usage.output_tokens": message.usage.output,
      ...(message.usage.cacheRead > 0
        ? { "gen_ai.usage.cache_read.input_tokens": message.usage.cacheRead }
        : {}),
      ...(message.usage.cacheWrite > 0
        ? { "gen_ai.usage.cache_creation.input_tokens": message.usage.cacheWrite }
        : {}),
      ...(costUsd !== undefined ? { "sjtu_skipper.cost.estimated_usd": costUsd } : {}),
    },
  });
  if (message.stopReason === "error") {
    span.setStatus({ code: SpanStatusCode.ERROR, message: message.errorMessage });
  }
  span.end(endTime);

  const tokens = meter.createHistogram("gen_ai.client.token.usage", { unit: "{token}" });
  for (const [tokenType, count] of [
    ["input", message.usage.input],
    ["output", message.usage.output],
    ["cache_read_input", message.usage.cacheRead],
    ["cache_write_input", message.usage.cacheWrite],
  ] as const) {
    if (count > 0) tokens.record(count, { ...baseAttrs, "gen_ai.token.type": tokenType });
  }
  meter
    .createHistogram("gen_ai.client.operation.duration", { unit: "s" })
    .record(options.durationMs / 1000, baseAttrs);
  if (costUsd !== undefined) {
    meter.createCounter("sjtu_skipper.gen_ai.cost", { unit: "USD" }).add(costUsd, baseAttrs);
  }
}
