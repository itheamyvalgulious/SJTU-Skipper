import { expect, test } from "bun:test";
import type { AgentMessage } from "@oh-my-pi/pi-agent-core";
import { INLINE_OUTPUT_CHARS } from "@oh-my-pi/pi-coding-agent/task/result-summary";
import { formatDelivery, type Member, type Published, readResult } from "./results";
import { ChildKind } from "./subagents";

const assistant: Published = {
  id: "assistant-1",
  run: 1,
  kind: ChildKind.ASSISTANT,
  status: "completed",
  output: "A1",
};
const report = {
  correct: false,
  explanation: "R1",
  confidence: 1,
  findings: [
    {
      title: "F1",
      body: "B1",
      priority: 0 as const,
      confidence: 1,
      file_path: "a.md",
      line_start: 1,
      line_end: 2,
    },
  ],
};
const review: Published = {
  id: "review",
  run: 1,
  kind: ChildKind.REVIEW,
  status: "completed",
  output: report,
};

function fixture(result: Published, messages: AgentMessage[] = []) {
  const member: Member = {
    id: result.id,
    role: result.kind,
    active: true,
    run: 1,
    results: new Map(),
  };
  const members = new Map([[member.id, member]]);
  return { member, read: (path: string) => readResult(path, members, () => messages) };
}

test("delivery counts the serialized envelope", () => {
  expect(formatDelivery(assistant)).toEqual(assistant);
  const size = INLINE_OUTPUT_CHARS - JSON.stringify({ ...assistant, output: "" }).length;
  const output = "a".repeat(size);
  expect(formatDelivery({ ...assistant, output }).output).toBe(output);
  for (const text of [`${output}b`, "\n".repeat(size), "\0".repeat(size)]) {
    const delivery = formatDelivery({ ...assistant, output: text });
    expect(delivery.url).toBe("agent://assistant-1?run=1");
    expect(delivery.output).toBeUndefined();
    expect(delivery.preview?.length).toBeGreaterThan(0);
    expect(text.startsWith(delivery.preview ?? "")).toBe(true);
    expect(JSON.stringify(delivery).length).toBeLessThanOrEqual(INLINE_OUTPUT_CHARS);
  }
});

test("review flags survive summary and do not change the report", () => {
  const flags = { passed: false, stale: true, exhausted: true as const, message: "M1" };
  expect(formatDelivery(review, flags)).toEqual({ ...review, ...flags });
  const output = { ...report, explanation: "r".repeat(INLINE_OUTPUT_CHARS) };
  const result = { ...review, output };
  const delivery = formatDelivery(result, flags);
  expect(delivery).toMatchObject({
    ...flags,
    correct: false,
    findings: 1,
    status: "completed",
    url: "agent://review?run=1",
  });
  expect(delivery.output).toBeUndefined();
  const { member, read } = fixture(result);
  member.results.set(1, result);
  member.run = 2;
  member.results.set(2, { ...review, run: 2 });
  expect(JSON.parse(read(delivery.url ?? ""))).toEqual(output);
  expect(JSON.parse(read("agent://review/findings/0?run=2"))).toEqual(report.findings[0]);
  expect(read("agent://review/correct")).toBe("false");
  expect(read("agent://review/explanation")).toBe("R1");
});

test("execution failures do not publish successful output", () => {
  for (const { id, kind } of [assistant, review]) {
    const failure: Published = { id, kind, run: 1, status: "failed", error: "E1" };
    expect(formatDelivery(failure)).toEqual(failure);
    const { member, read } = fixture(failure);
    member.results.set(1, failure);
    expect(read(`agent://${id}?run=1`)).toBe("E1");
  }
});

function exchange(): AgentMessage[] {
  return [
    { role: "user", timestamp: 1, content: "U111" },
    {
      role: "assistant",
      timestamp: 2,
      content: [
        { type: "thinking", thinking: "H222" },
        { type: "text", text: "A222" },
        { type: "toolCall", id: "t", name: "tool333", arguments: {} },
      ],
    } as AgentMessage,
    {
      role: "toolResult",
      timestamp: 3,
      toolCallId: "t",
      toolName: "tool333",
      isError: false,
      content: [{ type: "text", text: "R444" }],
    },
  ];
}

test("live progress separates resumed runs", () => {
  const { member, read } = fixture(assistant, exchange());
  const path = "agent://assistant-1";
  expect(JSON.parse(read(path))).toMatchObject({
    run: 1,
    active: true,
    calls: ["tool333"],
    text: "A222",
  });
  member.results.set(1, assistant);
  member.run = 2;
  expect(JSON.parse(read(path))).toMatchObject({ run: 2, active: true, previous: assistant });
  expect(JSON.parse(read(`${path}?run=2`)).previous).toBeUndefined();
  member.results.set(2, { ...assistant, run: 2, output: "A2" });
  member.active = false;
  expect(read(path)).toBe("A2");
  expect(read(`${path}?run=1`)).toBe("A1");
  expect(JSON.parse(read("history://"))).toMatchObject([
    { id: assistant.id, active: false, run: 2 },
  ]);
});

test("history uses live messages and hides reasoning", () => {
  const messages = exchange();
  const { read } = fixture(assistant, messages);
  const path = "history://assistant-1";
  const initial = read(path);
  for (const token of ["U111", "A222", "tool333"]) expect(initial).toContain(token);
  for (const token of ["H222", "R444"]) expect(initial).not.toContain(token);
  const detailed = read(`${path}?detail=result:normal,thinking:full`);
  expect(detailed).toContain("R444");
  expect(detailed).not.toContain("H222");
  messages.push({ role: "user", content: "U555".repeat(1000), timestamp: 4 });
  expect(read(`${path}?turns=-1`)).not.toContain("U111");
  expect(read(`${path}?turns=-1`)).toContain("U555");
  expect(read(`${path}?turns=1,1`)).not.toContain("U555");
  expect(read(`${path}?budget=500`).length).toBeLessThanOrEqual(500);
  expect(read(`${path}?budget=5000&turns=-1`)).toContain("U555".repeat(1000));
});

test("same addresses use separate member tables", () => {
  const first = fixture(assistant);
  const second = fixture(assistant);
  first.member.results.set(1, assistant);
  second.member.results.set(1, { ...assistant, output: "B1" });
  const address = "agent://assistant-1?run=1";
  expect(first.read(address)).toBe("A1");
  expect(second.read(address)).toBe("B1");
  expect(first.read(address)).toBe("A1");
});

test("long errors remain readable after another run", () => {
  const error = "E1".repeat(INLINE_OUTPUT_CHARS);
  const failure: Published = {
    id: assistant.id,
    kind: assistant.kind,
    run: 1,
    status: "failed",
    error,
  };
  const delivery = formatDelivery(failure);
  expect(delivery.status).toBe("failed");
  expect(delivery.error).toBe(error.slice(0, 5000));
  expect(delivery.output).toBeUndefined();
  const { member, read } = fixture(failure);
  member.results.set(1, failure);
  member.run = 2;
  member.results.set(2, { ...assistant, run: 2 });
  expect(read(delivery.url ?? "")).toBe(error);
  expect(read("agent://assistant-1")).toBe("A1");
});

test("reads reject external addresses and invalid selectors", () => {
  const { member, read } = fixture(review);
  member.results.set(1, review);
  for (const path of [
    "agent://123/review",
    "agent://other-review",
    "history://../review",
    "agent://review?run=2",
    "agent://review?run=0",
    "agent://review?run=1&run=2",
    "agent://review/constructor",
    "agent://review/findings/length",
    "agent://review/findings/1",
    "history://review?budget=499",
    "history://review?turns=1,",
    "history://review?detail=x",
    "history://review?run=1",
    "history://review/file",
    "file:///review",
  ])
    expect(() => read(path)).toThrow();
});
