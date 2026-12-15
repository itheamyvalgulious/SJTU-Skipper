import type { AgentMessage } from "@oh-my-pi/pi-agent-core";
import { type } from "@oh-my-pi/pi-ai";
import type { ToolDefinition } from "@oh-my-pi/pi-coding-agent/extensibility/extensions/types";
import { type Delivery, formatDelivery, type Member, type Published, readResult } from "./results";
import { finalReviewNotice, parseReviewReport, type ReviewGate, type ReviewRound } from "./review";
import { WorkspaceTool } from "./schemas";

export enum ChildKind {
  ASSISTANT = "assistant",
  REVIEW = "review",
}
export type ChildRun = { id: string; instruction: string } & (
  | { kind: ChildKind.ASSISTANT; resumed?: boolean }
  | { kind: ChildKind.REVIEW; operation: ReviewRound }
);
export interface Mail {
  from: string;
  to: string;
  message: string;
}
interface Options {
  role: string;
  limit: number;
  review?: ReviewGate;
  runChild(request: ChildRun, signal: AbortSignal): Promise<{ final_message: string }>;
  messages(id: string): readonly AgentMessage[] | undefined;
  closeChild(id: string): Promise<void>;
}
class Rejection extends Error {
  constructor(
    readonly code: string,
    readonly available?: number,
  ) {
    super(code);
  }
}
const EMPTY = type({});
const SPAWN = type({ tasks: "string[]" });
const REVIEW = type({ "message?": "string" });
const SEND = type({ to: "string", message: "string" });
function response(value: unknown, isError = false) {
  return {
    content: [{ type: "text" as const, text: JSON.stringify(value) }],
    details: {},
    isError,
  };
}
function tool(
  name: WorkspaceTool,
  label: string,
  description: string,
  parameters: ToolDefinition["parameters"],
  execute: (params: unknown, signal?: AbortSignal) => unknown,
): ToolDefinition {
  return {
    name,
    label,
    description,
    parameters,
    approval: "read",
    loadMode: "essential",
    execute: async (_id, params, signal) => {
      try {
        signal?.throwIfAborted();
        return response(await execute(params, signal));
      } catch (error) {
        if (error instanceof Rejection)
          return response({ code: error.code, available: error.available }, true);
        return response({ error: error instanceof Error ? error.message : String(error) }, true);
      }
    },
  };
}

export class SubagentGroup {
  readonly review?: ReviewGate;
  private members = new Map<string, Member>();
  private inbox = new Map<string, Mail[]>();
  private running = new Set<Promise<void>>();
  private ready: Array<() => Delivery> = [];
  private listeners = new Set<() => void>();
  private stop = new AbortController();
  private closing?: Promise<void>;
  private nextId = 1;
  private assistants = 0;
  private receipt?: Promise<{ id: string; round: number }>;
  constructor(private options: Options) {
    this.review = options.review;
    const root = this.register("main", options.role);
    root.active = true;
    root.run = 1;
  }
  private register(id: string, role: string) {
    const member: Member = { id, role, active: false, run: 0, results: new Map() };
    this.members.set(id, member);
    this.inbox.set(id, []);
    return member;
  }
  read(path: string): string {
    return readResult(path, this.members, (id) => this.options.messages(id) ?? []);
  }
  private notify() {
    for (const wake of this.listeners) wake();
  }
  // Reserve the slot before the first asynchronous session operation.
  private start(member: Member, run: (signal: AbortSignal) => Promise<() => Delivery>) {
    const assistant = member.id !== "review";
    if (assistant) ++this.assistants;
    member.startIndex = this.options.messages(member.id)?.length ?? 0;
    member.active = true;
    const { signal } = this.stop;
    const done = Promise.resolve().then(async () => {
      try {
        const deliver = await run(signal);
        if (!signal.aborted) this.ready.push(deliver);
      } finally {
        member.active = false;
        if (assistant) --this.assistants;
        this.running.delete(done);
        this.notify();
      }
    });
    this.running.add(done);
    return done;
  }
  private async execute(
    member: Member,
    request: ChildRun,
    signal: AbortSignal,
  ): Promise<() => Delivery> {
    const { id, run } = member;
    const { kind } = request;
    let result: Published;
    let deliver: () => Delivery;
    try {
      signal.throwIfAborted();
      const { final_message } = await this.options.runChild(request, signal);
      const output =
        request.kind === ChildKind.REVIEW
          ? parseReviewReport(
              final_message,
              request.operation.targets,
              this.review?.options.sceneId,
            )
          : final_message;
      result = { id, run, kind, status: "completed", output };
      deliver =
        typeof output === "string"
          ? () => formatDelivery(result)
          : () => this.reviewDelivery(result, output);
    } catch (error) {
      const failure = error instanceof Error ? error : new Error(String(error));
      result = { id, run, kind, status: "failed", error: failure.message };
      deliver = () =>
        kind === ChildKind.REVIEW ? this.reviewDelivery(result, failure) : formatDelivery(result);
    }
    if (!signal.aborted) member.results.set(run, result);
    return deliver;
  }
  private reviewDelivery(result: Published, report: Parameters<ReviewGate["takeDelivery"]>[0]) {
    if (!this.review) throw new Rejection("inactive");
    this.receipt = undefined;
    return formatDelivery(result, this.review.takeDelivery(report));
  }
  private capacityError(count: number) {
    const available = this.options.limit - this.assistants;
    if (count > available) return new Rejection("capacity", available);
  }
  wake(id: string, instruction: string) {
    const member = this.members.get(id);
    return !!member && !member.active && !this.closed && !this.resume(member, instruction, false);
  }
  private resume(member: Member, instruction: string, synthetic: boolean) {
    if (member.id === "review" || !this.options.messages(member.id))
      return new Rejection("inactive");
    const error = this.capacityError(1);
    if (error) return error;
    this.launch(member, instruction, synthetic);
  }
  private launch(member: Member, instruction: string, resumed: boolean) {
    ++member.run;
    this.start(member, (signal) =>
      this.execute(
        member,
        {
          kind: ChildKind.ASSISTANT,
          id: member.id,
          instruction,
          resumed,
        },
        signal,
      ),
    );
  }
  spawn(tasks: readonly string[]): string[] {
    this.stop.signal.throwIfAborted();
    if (this.options.role !== "note_writer") throw new Rejection("inactive");
    if (!tasks.length || tasks.some((task) => !task.trim())) throw new Rejection("empty_task");
    const error = this.capacityError(tasks.length);
    if (error) throw error;
    return tasks.map((task) => {
      const member = this.register(`assistant-${this.nextId++}`, "note_assistant");
      this.launch(member, task, false);
      return member.id;
    });
  }
  async requestReview(message?: string) {
    this.stop.signal.throwIfAborted();
    const gate = this.review;
    if (!gate) throw new Rejection("inactive");
    if (this.receipt) return this.receipt;
    if (gate.exhausted()) {
      const satisfied = gate.satisfied();
      const scene = gate.sceneResult();
      const passed = scene ? !scene.stale && scene.report.route === "pass" : satisfied;
      return { passed, ...finalReviewNotice };
    }
    const id = "review";
    const member = this.members.get(id) ?? this.register(id, gate.options.role);
    const accepted = Promise.withResolvers<{ id: string; round: number }>();
    this.receipt = accepted.promise;
    const done = this.start(member, async (signal) => {
      signal.throwIfAborted();
      const operation = await gate.prepare(message);
      signal.throwIfAborted();
      member.run = operation.round;
      accepted.resolve({ id, round: operation.round });
      return this.execute(
        member,
        {
          kind: ChildKind.REVIEW,
          id,
          instruction: operation.prompt,
          operation,
        },
        signal,
      );
    });
    done.catch((error) => {
      this.receipt = undefined;
      if (!member.run) {
        this.members.delete(id);
        this.inbox.delete(id);
      }
      accepted.reject(error);
    });
    return accepted.promise;
  }
  async waitForReview(): Promise<void> {
    if (this.review?.options.sceneId !== undefined && this.running.size)
      await Promise.all(this.running);
  }
  private async requestSceneReview(message?: string, signal?: AbortSignal) {
    const duplicate = this.receipt !== undefined;
    const generation = this.waitGeneration;
    const receipt = await this.requestReview(message);
    if (duplicate || !("round" in receipt)) return receipt;
    await this.waitForReview();
    // The main loop delivers the report if steering interrupted this tool.
    if (signal?.aborted || this.closed || generation !== this.waitGeneration) return receipt;
    return this.take();
  }
  hasMail(id: string) {
    return !!this.inbox.get(id)?.length;
  }
  drain(id: string) {
    return this.inbox.get(id)?.splice(0) ?? [];
  }
  private send(from: string, { to, message }: typeof SEND.infer) {
    if (!this.members.get(from)?.active || this.stop.signal.aborted)
      throw new Rejection("inactive");
    if (!message.trim()) throw new Rejection("empty_message");
    if (from === to) throw new Rejection("self");
    const mail = { from, to, message };
    if (to === "all") {
      const recipients = [...this.members.values()].filter((m) => m.active && m.id !== from);
      if (!recipients.length) throw new Rejection("no_recipients");
      for (const member of recipients) this.inbox.get(member.id)?.push(mail);
      if (from === "main") this.notify();
    } else {
      const target = this.members.get(to);
      if (!target) throw new Rejection("unknown_agent");
      if (!target.active) {
        const error = this.resume(target, JSON.stringify(mail), true);
        if (error) throw error;
      } else {
        this.inbox.get(to)?.push(mail);
        if (to === "main") this.notify();
      }
    }
    return {};
  }
  take() {
    return this.ready.shift()?.();
  }
  hasPending() {
    return this.running.size > 0 || this.ready.length > 0;
  }
  waitForPending(signal?: AbortSignal): Promise<void> {
    if (
      signal?.aborted ||
      this.stop.signal.aborted ||
      !this.running.size ||
      this.ready.length ||
      this.hasMail("main")
    )
      return Promise.resolve();
    return new Promise((resolve) => {
      const wake = () => {
        this.listeners.delete(wake);
        signal?.removeEventListener("abort", wake);
        resolve();
      };
      this.listeners.add(wake);
      signal?.addEventListener("abort", wake, { once: true });
    });
  }
  private waitGeneration = 0;
  interruptWait() {
    ++this.waitGeneration;
    this.notify();
  }
  async wait(signal?: AbortSignal): Promise<Delivery | Mail | undefined> {
    const generation = this.waitGeneration;
    while (generation === this.waitGeneration && !signal?.aborted && !this.stop.signal.aborted) {
      const next = this.take() ?? this.inbox.get("main")?.shift();
      if (next || !this.running.size) return next;
      await this.waitForPending(signal);
    }
  }
  tools(self: string): ToolDefinition[] {
    const tools = [
      tool(
        WorkspaceTool.LIST_AGENTS,
        "List agents",
        "List local addresses, roles and activity.",
        EMPTY,
        () => ({
          self,
          agents: [...this.members.values()]
            .filter((member) => member.id !== "review" || member.active)
            .map(({ id, role, active }) => ({ id, role, active })),
        }),
      ),
      tool(
        WorkspaceTool.SEND_MESSAGE,
        "Send a message",
        "Send context to a local address. Use all for active peers. A direct message can restart an idle assistant.",
        SEND,
        (params) => this.send(self, SEND.assert(params)),
      ),
    ];
    if (self !== "main") return tools;
    const canSpawn = this.options.role === "note_writer" && this.options.limit > 0;
    if (canSpawn) {
      tools.push(
        tool(
          WorkspaceTool.SPAWN_SUBAGENT,
          "Start assistants",
          [
            `Start up to ${this.options.limit} assistants concurrently.`,
            "Assign one task per assistant. Specify source locations and diagram names.",
            "All writers share one directory. Avoid simultaneous writes to the same file.",
            "Check references after delivery. Request review when edits are stable.",
          ].join(" "),
          SPAWN,
          (params) => ({ ids: this.spawn(SPAWN.assert(params).tasks) }),
        ),
      );
    }
    const scene = this.review?.options.sceneId !== undefined;
    if (this.review) {
      tools.push(
        tool(
          WorkspaceTool.REQUEST_REVIEW,
          "Review saved files",
          scene
            ? "Freeze the saved scene and wait for independent review. Read output or use the result URL. A duplicate request returns only a receipt. A receipt is not a report."
            : "Freeze the saved files for independent review. Describe fixes or dispute findings with evidence. The receipt is not a report.",
          REVIEW,
          (params, signal) => {
            const { message } = REVIEW.assert(params);
            return scene ? this.requestSceneReview(message, signal) : this.requestReview(message);
          },
        ),
      );
    }
    if (canSpawn || (this.review && !scene)) {
      tools.push(
        tool(
          WorkspaceTool.WAIT_SUBAGENT,
          "Wait for a result",
          "Receive one result or message. If no tasks remain, the tool returns pending: false.",
          EMPTY,
          async (_, signal) => (await this.wait(signal)) ?? { pending: this.hasPending() },
        ),
      );
    }
    return tools;
  }
  get closed() {
    return this.stop.signal.aborted;
  }
  close(): Promise<void> {
    this.closing ??= this.shutdown();
    return this.closing;
  }
  private async shutdown() {
    this.stop.abort();
    this.ready.length = 0;
    this.inbox.clear();
    this.notify();
    await Promise.allSettled(this.running);
    const ids = [...this.members.keys()].filter((id) => id !== "main");
    this.members.clear();
    this.receipt = undefined;
    const failures: unknown[] = [];
    for (const id of ids) {
      try {
        await this.options.closeChild(id);
      } catch (error) {
        failures.push(error);
      }
    }
    if (failures.length) throw new AggregateError(failures);
  }
}
