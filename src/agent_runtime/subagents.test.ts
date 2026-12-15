import { expect, test } from "bun:test";
import { WorkspaceTool } from "./schemas";
import { type ChildRun, SubagentGroup } from "./subagents";

function fixture(limit = 2) {
  const requests: ChildRun[] = [];
  const replies = Array.from({ length: 5 }, () => Promise.withResolvers<string>());
  const closed: string[] = [];
  const initialized = new Set<string>();
  const group = new SubagentGroup({
    role: "note_writer",
    limit,
    messages: (id) => (initialized.has(id) ? [] : undefined),
    async closeChild(id) {
      closed.push(id);
    },
    async runChild(request, signal) {
      const reply = replies[requests.push(request) - 1];
      if (request.instruction === "unavailable") throw new Error();
      initialized.add(request.id);
      signal.addEventListener("abort", () => reply.reject(signal.reason), { once: true });
      return { final_message: await reply.promise };
    },
  });
  async function call(self: string, name: WorkspaceTool, params: Record<string, unknown>) {
    const tool = group.tools(self).find((item) => item.name === name);
    if (!tool) throw new Error();
    const result = await tool.execute("call", params, undefined, undefined, {} as never);
    const block = result.content[0];
    if (block?.type !== "text") throw new Error();
    return { value: JSON.parse(block.text), failed: "isError" in result && result.isError };
  }
  const send = (from: string, to: string, message: string) =>
    call(from, WorkspaceTool.SEND_MESSAGE, { to, message });
  return { group, requests, replies, closed, send, call };
}

test("user and peer wakes share capacity", async () => {
  const { group, replies, send } = fixture(1);
  const [id] = group.spawn(["a"]);
  replies[0].resolve("A");
  await group.wait();
  group.spawn(["b"]);
  expect(group.wake(id, "u")).toBe(false);
  expect((await send("main", id, "p")).value).toEqual({ code: "capacity", available: 0 });
  replies[1].resolve("B");
  await group.wait();
  expect(group.wake(id, "u")).toBe(true);
  replies[2].resolve("C");
  expect(await group.wait()).toMatchObject({ id, run: 2 });
});

test("batch reservations are atomic and end before delivery", async () => {
  const { group, call, requests, replies } = fixture();
  const spawn = (tasks: string[]) => call("main", WorkspaceTool.SPAWN_SUBAGENT, { tasks });
  expect((await spawn(["a", " "])).failed).toBe(true);
  const first = spawn(["a"]);
  expect(await spawn(["b", "c"])).toEqual({
    failed: true,
    value: { code: "capacity", available: 1 },
  });
  expect((await first).value.ids).toEqual(["assistant-1"]);
  expect(group.spawn(["b"])).toEqual(["assistant-2"]);
  await Promise.resolve();
  expect(requests.map((r) => r.instruction)).toEqual(["a", "b"]);
  replies[1].reject(new Error("E1"));
  await group.waitForPending();
  expect(group.spawn(["c"])).toEqual(["assistant-3"]);
  expect(await group.wait()).toMatchObject({ id: "assistant-2", status: "failed", error: "E1" });
  replies[0].resolve("A");
  replies[2].resolve("C");
  expect(await group.wait()).toMatchObject({ output: "A" });
  expect(await group.wait()).toMatchObject({ output: "C" });
  expect((await call("main", WorkspaceTool.WAIT_SUBAGENT, {})).value).toEqual({ pending: false });
});

test("user interruption leaves the assistant and its result intact", async () => {
  const { group, replies, call } = fixture();
  const [id] = group.spawn(["a"]);
  const waiting = call("main", WorkspaceTool.WAIT_SUBAGENT, {});
  group.interruptWait();
  expect((await waiting).value).toEqual({ pending: true });
  replies[0].resolve("A");
  expect(await group.wait()).toMatchObject({ id, status: "completed" });
  expect(group.take()).toBeUndefined();
});
test("direct mail wakes a waiter but peer broadcasts stay quiet", async () => {
  const { group, send, closed } = fixture();
  const other = fixture();
  const [a, b] = group.spawn(["a", "b"]);
  other.group.spawn(["a", "b"]);
  let awake = false;
  const waiting = group.wait().then((value) => {
    awake = true;
    return value;
  });
  await send(a, "all", "1");
  expect(awake).toBe(false);
  expect(group.drain(a)).toEqual([]);
  expect(group.drain(b)).toEqual([{ from: a, to: "all", message: "1" }]);
  expect(other.group.drain(b)).toEqual([]);
  await send(b, "main", "2");
  expect(await waiting).toEqual({ from: a, to: "all", message: "1" });
  expect(group.drain("main")).toEqual([{ from: b, to: "main", message: "2" }]);
  expect(group.hasMail("main")).toBe(false);
  await Promise.all([group.close(), group.close(), other.group.close()]);
  expect(closed.sort()).toEqual([a, b]);
  expect(group.take()).toBeUndefined();
});

test("a resumed assistant keeps unread runs and receives later mail once", async () => {
  const { group, requests, send, replies } = fixture(1);
  const [id] = group.spawn(["draft"]);
  const large = "x".repeat(100000);
  replies[0].resolve(large);
  await group.waitForPending();
  await Promise.all([send("main", id, "one"), send("main", id, "two")]);
  expect(requests).toHaveLength(2);
  expect(JSON.parse(requests[1].instruction)).toEqual({ from: "main", to: id, message: "one" });
  expect(group.drain(id)).toEqual([{ from: "main", to: id, message: "two" }]);
  expect(group.drain(id)).toEqual([]);
  expect(() => group.spawn(["other"])).toThrow();
  replies[1].resolve("updated");
  expect(group.take()).toMatchObject({ id, run: 1, url: `agent://${id}?run=1` });
  expect(await group.wait()).toMatchObject({ id, run: 2, output: "updated" });
  expect(group.read(`agent://${id}?run=1`)).toBe(large);
  await group.close();
  expect(() => group.read(`agent://${id}`)).toThrow();
});

test("invalid recipients cannot start a session", async () => {
  const { group, requests, send } = fixture();
  const [id] = group.spawn(["unavailable"]);
  expect(await group.wait()).toMatchObject({ id, status: "failed" });
  for (const [to, message, code] of [
    [id, "x", "inactive"],
    [id, " ", "empty_message"],
    ["main", "x", "self"],
    ["all", "x", "no_recipients"],
    [`owner-${id}`, "x", "unknown_agent"],
  ]) {
    expect(await send("main", to, message)).toEqual({ failed: true, value: { code } });
  }
  expect(requests).toHaveLength(1);
});

test("semester_writer and semester_review expose and run spawn_subagent when limit > 0", async () => {
  for (const role of ["semester_writer", "semester_review"]) {
    const assistantRole = role === "semester_writer" ? "semester_assistant" : "semester_review_assistant";
    const requests: ChildRun[] = [];
    const reply = Promise.withResolvers<string>();
    const enabled = new SubagentGroup({
      role,
      limit: 2,
      assistantRole,
      messages: () => undefined,
      closeChild: async () => {},
      runChild: async (request) => {
        requests.push(request);
        return { final_message: await reply.promise };
      },
    });
    expect(enabled.tools("main").map((t) => t.name)).toContain(WorkspaceTool.SPAWN_SUBAGENT);
    expect(enabled.tools("main").map((t) => t.name)).toContain(WorkspaceTool.WAIT_SUBAGENT);

    const spawnTool = enabled.tools("main").find((t) => t.name === WorkspaceTool.SPAWN_SUBAGENT);
    const listTool = enabled.tools("main").find((t) => t.name === WorkspaceTool.LIST_AGENTS);
    if (!spawnTool || !listTool) throw new Error("missing subagent tools");

    const spawned = await spawnTool.execute("call", { tasks: ["t1"] }, undefined, undefined, {} as never);
    const block = spawned.content[0];
    if (block?.type !== "text") throw new Error("expected text result");
    expect("isError" in spawned && spawned.isError).toBe(false);
    expect(JSON.parse(block.text)).toEqual({ ids: ["assistant-1"] });

    const listed = await listTool.execute("list", {}, undefined, undefined, {} as never);
    const listBlock = listed.content[0];
    if (listBlock?.type !== "text") throw new Error("expected text result");
    expect(JSON.parse(listBlock.text)).toMatchObject({
      self: "main",
      agents: expect.arrayContaining([
        { id: "assistant-1", role: assistantRole, active: true },
      ]),
    });

    reply.resolve("done");
    expect(await enabled.wait()).toMatchObject({ id: "assistant-1", output: "done" });
    expect(requests).toHaveLength(1);
    expect(requests[0]?.instruction).toBe("t1");
    await enabled.close();

    const disabled = new SubagentGroup({
      role,
      limit: 0,
      messages: () => undefined,
      closeChild: async () => {},
      runChild: async () => ({ final_message: "" }),
    });
    expect(disabled.tools("main").map((t) => t.name)).not.toContain(WorkspaceTool.SPAWN_SUBAGENT);
  }
});
