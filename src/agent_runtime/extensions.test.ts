import { expect, test } from "bun:test";
import { completionHooks } from "./extensions";

const report = JSON.stringify({
  correct: true,
  explanation: "Checked",
  confidence: 1,
  findings: [],
});

test("report rejection and plugin rejection preserve deterministic order", async () => {
  const calls: string[] = [];
  const reasons = await completionHooks(
    "not json",
    ["note.md"],
    [
      { owner: "b", id: "a", priority: 0 },
      { owner: "a", id: "z", priority: 0 },
      { owner: "a", id: "a", priority: 0 },
      { owner: "z", id: "first", priority: -1 },
    ],
    async (name) => {
      calls.push(name);
      return name === "a/a" ? { continue: "Read the saved note." } : null;
    },
  );
  expect(calls).toEqual(["z/first", "a/a", "a/z", "b/a"]);
  expect(reasons).toHaveLength(2);
  expect(reasons[1]?.startsWith("[a/a]")).toBe(true);
});

test("hook failures cannot approve completion", async () => {
  const failure = new Error("Check failed");
  await expect(
    completionHooks(report, ["note.md"], [{ owner: "a", id: "check", priority: 0 }], async () => {
      throw failure;
    }),
  ).rejects.toBe(failure);
  await expect(
    completionHooks(report, ["note.md"], [{ owner: "a", id: "check", priority: 0 }], async () => ({
      continue: " ",
    })),
  ).rejects.toThrow(Error);
});

test("diagram checks use the last render of each file and keep unresolved failures", async () => {
  const a = "tikz-graphs/a.tex";
  const b = "tikz-graphs/b.tex";
  const call = (details: object, name = "render_tikz") => ({
    name,
    arguments: {},
    result: { details },
  });
  const toolCalls = [call({ ok: false }), call({ file: a, ok: true }, "other")];
  const check = (text: string) =>
    completionHooks(text, [a, b], [], async () => null, {
      changedTargets: [a],
      failedTargets: [b],
      toolCalls,
    });
  const failed = (priority: number, correct = false) =>
    JSON.stringify({
      correct,
      explanation: "Render failed",
      confidence: 1,
      findings: [
        {
          title: "Invalid source",
          body: "Check command",
          priority,
          confidence: 1,
          file_path: b,
          line_start: 1,
          line_end: 1,
        },
      ],
    });
  expect(await check(failed(0))).toHaveLength(1);
  toolCalls.push(call({ file: a, ok: false }));
  expect(await check(failed(0))).toHaveLength(1);
  toolCalls.push(call({ file: a, ok: true }));
  expect(await check(failed(1))).toHaveLength(1);
  expect(await check(failed(0, true))).toHaveLength(1);
  expect(await check(failed(0))).toEqual([]);
  toolCalls.push(call({ file: b, ok: true }));
  expect(await check(report)).toEqual([]);
});
test("ordinary roles do not require a JSON review report", async () => {
  const reasons = await completionHooks(
    "Plain answer",
    undefined,
    [{ owner: "a", id: "output", priority: 0 }],
    async () => null,
  );
  expect(reasons).toEqual([]);
});
