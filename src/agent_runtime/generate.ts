import type {
  Api,
  AssistantMessage,
  ImageContent,
  Message,
  Model,
  SimpleStreamOptions,
  TextContent,
} from "@oh-my-pi/pi-ai";
import { streamSimple } from "@oh-my-pi/pi-ai";
import * as AIError from "@oh-my-pi/pi-ai/error";
import { type Emit, type GenerateInput, ReasoningMode, RuntimeEvent } from "./schemas";
import { type ModelAttempt, modelOutcome } from "./telemetry";

enum AttemptOutcome {
  THINKING_LOOP = "thinking_loop",
  ERROR = "error",
  SUCCESS = "success",
}

enum GenerationErrorCode {
  THINKING_LOOP = "thinking_loop",
  TRANSIENT_PROVIDER = "transient_provider",
}

export async function generate(
  model: Model<Api>,
  apiKey: SimpleStreamOptions["apiKey"],
  input: GenerateInput,
  emit: Emit,
  signal: AbortSignal,
  onAttempt: (attempt: ModelAttempt) => void,
) {
  const systemPrompts = input.system_prompt ? [input.system_prompt] : [];
  const messages: Message[] = [];
  const board = input.board_recognition === true;
  for (const message of input.messages) {
    if (message.role === "system") {
      systemPrompts.push(
        typeof message.content === "string"
          ? message.content
          : message.content.map((part) => part.text).join("\n"),
      );
      continue;
    }
    const content: (TextContent | ImageContent)[] = [];
    if (typeof message.content === "string") content.push({ type: "text", text: message.content });
    else
      for (const part of message.content) {
        if (part.type === "text") content.push({ type: "text", text: part.text });
        else {
          const url = part.image_url.url;
          const separator = url.indexOf(",");
          content.push({
            type: "image",
            mimeType: url.slice(5, url.indexOf(";")),
            data: url.slice(separator + 1),
          });
        }
      }
    if (message.role === "assistant") {
      messages.push({
        role: "assistant",
        content,
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: {
          input: 0,
          output: 0,
          cacheRead: 0,
          cacheWrite: 0,
          totalTokens: 0,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
        },
        stopReason: "stop",
        timestamp: Date.now(),
      });
    } else messages.push({ role: message.role, content, timestamp: Date.now() });
  }
  const context = { systemPrompt: systemPrompts, messages };
  const options: SimpleStreamOptions = {
    apiKey,
    signal,
    maxTokens: input.max_tokens ?? undefined,
    temperature: input.temperature ?? undefined,
    reasoning:
      input.reasoning === ReasoningMode.OFF || input.reasoning === ReasoningMode.AUTO
        ? undefined
        : input.reasoning,
    forceReasoningOff: input.reasoning === ReasoningMode.OFF,
  };
  if (board) signal.throwIfAborted();
  const started = performance.now();
  let result: AssistantMessage | undefined;
  let failure: unknown;
  try {
    const events = streamSimple(model, context, options);
    for await (const event of events) {
      if (board) continue;
      if (event.type === "text_delta") emit(RuntimeEvent.LLM_DELTA, { text: event.delta });
      if (event.type === "thinking_delta") emit(RuntimeEvent.LLM_REASONING, { text: event.delta });
    }
    result = await events.result();
  } catch (error) {
    failure = error;
    throw error;
  } finally {
    onAttempt({
      message: result,
      durationMs: performance.now() - started,
      outcome: modelOutcome(result, signal, failure),
    });
  }
  if (board) {
    const thinkingLoop =
      result.stopReason === "error" && AIError.is(result.errorId, AIError.Flag.ThinkingLoop);
    emit(RuntimeEvent.LLM_ATTEMPT, {
      attempt: 1,
      outcome: thinkingLoop
        ? AttemptOutcome.THINKING_LOOP
        : result.stopReason === "error" || result.stopReason === "aborted"
          ? AttemptOutcome.ERROR
          : AttemptOutcome.SUCCESS,
      ...(result.errorMessage ? { error: result.errorMessage } : {}),
    });
    signal.throwIfAborted();
    const errorId = result.stopReason === "error" ? AIError.classifyMessage(result) : 0;
    const loop = AIError.is(errorId, AIError.Flag.ThinkingLoop);
    // The provider owns request retries. Only temporary service failures can leave a gap.
    const transient =
      (AIError.is(errorId, AIError.Flag.Transient) || AIError.is(errorId, AIError.Flag.Timeout)) &&
      !(errorId & (AIError.Flag.AuthFailed | AIError.Flag.UsageLimit | AIError.Flag.AccountPolicy));
    if (loop || transient) {
      return {
        content: "",
        model: result.model,
        provider: result.provider,
        finish_reason: result.stopReason,
        usage: result.usage,
        error: {
          code: loop ? GenerationErrorCode.THINKING_LOOP : GenerationErrorCode.TRANSIENT_PROVIDER,
          message: loop
            ? "VLM transcription repeated after SDK recovery"
            : (result.errorMessage ?? "Board recognition service unavailable"),
        },
      };
    }
  }
  if (result.stopReason === "error" || result.stopReason === "aborted")
    throw new Error(result.errorMessage ?? result.stopReason);
  const content = result.content
    .filter((p) => p.type === "text")
    .map((p) => p.text)
    .join("\n");
  if (board && result.stopReason === "stop") emit(RuntimeEvent.LLM_DELTA, { text: content });
  return {
    content,
    model: result.model,
    provider: result.provider,
    finish_reason: result.stopReason,
    usage: result.usage,
  };
}
