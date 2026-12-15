import type { AgentMessage } from "@oh-my-pi/pi-agent-core";
import {
  renderTranscriptMessages,
  TRANSCRIPT_KINDS,
  TRANSCRIPT_LEVELS,
  type TranscriptViewOptions,
} from "@oh-my-pi/pi-coding-agent/session/transcript-view";
import { INLINE_OUTPUT_CHARS } from "@oh-my-pi/pi-coding-agent/task/result-summary";
import type { AnyReviewReport, ReviewDelivery, SceneReviewReport } from "./review";
import type { ChildKind } from "./subagents";

export interface Published {
  id: string;
  run: number;
  kind: ChildKind;
  status: "completed" | "failed";
  output?: string | AnyReviewReport;
  error?: string;
}

export interface Member {
  id: string;
  role: string;
  active: boolean;
  startIndex?: number;
  run: number;
  results: Map<number, Published>;
}

export interface Delivery extends Published, Partial<ReviewDelivery> {
  url?: string;
  preview?: string;
  correct?: boolean;
  findings?: number;
  route?: SceneReviewReport["route"];
  scene_id?: string;
}

export function formatDelivery(result: Published, flags?: ReviewDelivery): Delivery {
  const delivery: Delivery = { ...result, ...flags };
  if (JSON.stringify(delivery).length <= INLINE_OUTPUT_CHARS) return delivery;

  delivery.url = `agent://${result.id}?run=${result.run}`;
  delete delivery.output;
  if (typeof result.output === "object") {
    delivery.correct = result.output.correct;
    delivery.findings = result.output.findings.length;
    if ("route" in result.output) {
      delivery.route = result.output.route;
      delivery.scene_id = result.output.scene_id;
    }
  } else {
    // Measure escaped text, not only the number of source characters.
    const text = result.error ?? result.output ?? "";
    const key = result.status === "failed" ? "error" : "preview";
    let end = Math.min(text.length, 5000);
    do {
      delivery[key] = text.slice(0, end);
      end = Math.floor(end / 2);
    } while (end && JSON.stringify(delivery).length > INLINE_OUTPUT_CHARS);
  }
  return delivery;
}

function historyOptions(id: string, query: URLSearchParams): TranscriptViewOptions {
  const size = query.get("budget");
  const budget = size === null ? Infinity : Number(size);
  if (size !== null && (!/^\d+$/.test(size) || !Number.isSafeInteger(budget) || budget < 500))
    throw new Error("Specify a history budget of at least 500 characters.");
  const range = query.get("turns");
  let turns: TranscriptViewOptions["turns"];
  if (range !== null) {
    if (!/^-?\d+(,-?\d+)?$/.test(range)) throw new Error("Invalid turn range.");
    const [first, last] = range.split(",").map(Number);
    turns = last === undefined ? first : [first, last];
  }
  const requested = query.get("detail");
  const options = { title: id, budget, turns, window: undefined };
  const level = TRANSCRIPT_LEVELS.find((item) => item === requested);
  if (level && level !== "auto")
    return {
      ...options,
      detail: { user: level, assistant: level, call: level, result: level, thinking: "omit" },
    };
  const detail: Exclude<TranscriptViewOptions["detail"], string> = {
    result: "omit",
    thinking: "omit",
  };
  if (size === null && level !== "auto") {
    detail.user = detail.assistant = "full";
    detail.call = "normal";
  }
  if (requested !== null && !level) {
    for (const pair of requested.split(",")) {
      const [name, value, extra] = pair.split(":");
      const kind = TRANSCRIPT_KINDS.find((item) => item === name);
      const setting = TRANSCRIPT_LEVELS.find((item) => item === value);
      if (!kind || !setting || extra !== undefined) throw new Error("Invalid history detail.");
      if (kind !== "thinking") detail[kind] = setting;
    }
  }
  return { ...options, detail };
}

function progress(member: Member, messages: readonly AgentMessage[]) {
  let text: string | undefined;
  let calls: string[] | undefined;
  for (let i = messages.length - 1; i >= (member.startIndex ?? 0); --i) {
    const message = messages[i];
    if (message.role === "user") break;
    if (message.role !== "assistant") continue;
    calls ??= message.content.flatMap((part) => (part.type === "toolCall" ? [part.name] : []));
    text = message.content
      .flatMap((part) => (part.type === "text" ? [part.text] : []))
      .join("\n")
      .trim();
    if (text) break;
  }
  return { id: member.id, run: member.run, active: member.active, calls, text };
}

function select(result: Published, fields: string[]): string {
  let value: unknown = result.error ?? result.output;
  for (const field of fields) {
    if (
      !value ||
      typeof value !== "object" ||
      !Object.hasOwn(value, field) ||
      (Array.isArray(value) && !/^(0|[1-9]\d*)$/.test(field))
    )
      throw new Error(`Unknown result field: ${field}`);
    value = (value as Record<string, unknown>)[field];
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

export function readResult(
  path: string,
  members: ReadonlyMap<string, Member>,
  messages: (id: string) => readonly AgentMessage[],
): string {
  if (path === "history://")
    return JSON.stringify(
      Array.from(members.values(), ({ id, role, active, run }) => ({ id, role, active, run })),
    );
  // Match literal local addresses before any URL parser can normalize path segments.
  const match = /^(agent|history):\/\/([\w-]+)((?:\/[\w-]+)*)(?:\?([^#]+))?$/.exec(path);
  if (!match) throw new Error("Invalid member address.");
  const [, scheme, id, suffix, search] = match;
  const member = members.get(id);
  if (!member) throw new Error(`Unknown member: ${id}`);
  const query = new URLSearchParams(search);
  const allowed = scheme === "history" ? ["detail", "turns", "budget"] : ["run"];
  for (const key of query.keys())
    if (!allowed.includes(key) || query.getAll(key).length !== 1)
      throw new Error(`Invalid selector: ${key}`);
  if (scheme === "history") {
    if (suffix) throw new Error("History addresses do not accept fields.");
    const options = historyOptions(id, query);
    return renderTranscriptMessages(messages(id), options).text;
  }
  const requested = query.get("run");
  if (requested !== null && !/^[1-9]\d*$/.test(requested)) throw new Error("Invalid run number.");
  const run = requested === null ? member.run : Number(requested);
  const fields = suffix.split("/").slice(1);
  const result = member.results.get(run);
  if (result) return select(result, fields);
  if (run !== member.run) throw new Error(`Unknown run: ${run}`);
  const previous = requested === null ? member.results.get(run - 1) : undefined;
  if (fields.length) {
    if (!previous) throw new Error("No result is available.");
    return select(previous, fields);
  }
  const state = progress(member, messages(id));
  return JSON.stringify(previous ? { ...state, previous } : state);
}
