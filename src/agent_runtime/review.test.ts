import { test, expect } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { ReviewGate, parseReviewReport } from "./review";

const reviewScope = {
  role: "note_review",
  targets: ["note_knowledge.md", "note_gossip.md", "note_notice.md"],
  sources: ["lecture_source.md"],
};

test("edits require the unified reviewer again", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "note-review-"));
  try {
    for (const name of [
      "lecture_source.md",
      "note_knowledge.md",
      "note_gossip.md",
      "note_notice.md",
    ])
      await Bun.write(path.join(directory, name), "Original");
    const seen: string[] = [];
    let fail = true;
    const gate = new ReviewGate(
      directory,
      {
        prompt: "coverage and correctness",
        system: "Review",
        maxRounds: 3,
        ...reviewScope,
      },
      async (role, _prompt, files) => {
        // biome-ignore lint/style/noNonNullAssertion: The review scope includes this file, which the test creates before review.
        seen.push(`${role}:${await Bun.file(files["note_knowledge.md"]!).text()}`);
        const incorrect = fail;
        return JSON.stringify({
          correct: !incorrect,
          explanation: incorrect ? "Missing theorem condition" : "No blocking defects",
          confidence: 1,
          findings: [
            {
              title: incorrect ? "Restore condition" : "Shorten title",
              body: incorrect
                ? "Source requires the condition; omission changes the theorem."
                : "Optional wording with unchanged meaning.",
              priority: incorrect ? 2 : 3,
              confidence: 1,
              file_path: "note_knowledge.md",
              line_start: 1,
              line_end: 1,
            },
          ],
        });
      },
    );
    const tool = gate.tool();
    const run = () => tool.execute("review", {}, undefined, undefined, {} as never);
    expect(await gate.satisfied()).toBe(false);
    const failed = await run();
    const content = failed.content.find((block) => block.type === "text");
    if (content?.type !== "text") throw new Error("Missing review report");
    const failedReport = JSON.parse(content.text);
    expect(failedReport.passed).toBe(false);
    expect(failedReport.report.correct).toBe(false);
    expect(failedReport.report.findings).toHaveLength(1);
    expect(failedReport).not.toHaveProperty("review");
    expect(await gate.satisfied()).toBe(false);
    await Bun.write(path.join(directory, "note_knowledge.md"), "Corrected");
    // A writer's final reply does not change the gate.
    expect(await gate.satisfied()).toBe(false);
    fail = false;
    await tool.execute(
      "review",
      { message: "Restored the source condition. Recheck the theorem." },
      undefined,
      undefined,
      {} as never,
    );
    expect(await gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, "note_notice.md"), "Changed after passing");
    expect(await gate.satisfied()).toBe(false);
    await run();
    expect(await gate.satisfied()).toBe(true);
    expect(seen.sort()).toEqual(
      ["note_review:Original", "note_review:Corrected", "note_review:Corrected"].sort(),
    );
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

const correct = JSON.stringify({
  correct: true,
  explanation: "Checked",
  confidence: 1,
  findings: [],
});

async function reviewFiles(directory: string) {
  for (const name of ["lecture_source.md", "note_knowledge.md", "note_gossip.md", "note_notice.md"])
    await Bun.write(path.join(directory, name), "Original");
}

test("a message-interrupted wait preserves acceptance and delivers once", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-live-"));
  const started = Promise.withResolvers<void>();
  const finish = Promise.withResolvers<string>();
  let reviewerSignal: AbortSignal | undefined;
  let calls = 0;
  try {
    await reviewFiles(directory);
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 2, ...reviewScope },
      async (_role, _prompt, _files, signal) => {
        ++calls;
        reviewerSignal = signal;
        started.resolve();
        return calls === 1 ? finish.promise : correct;
      },
    );
    const abort = new AbortController();
    const pending = gate.tool().execute("r1", {}, abort.signal, undefined, {} as never);
    await started.promise;
    abort.abort();
    const result = await pending;
    expect(result.content).toEqual([{ type: "text", text: '{"pending":true}' }]);
    expect(reviewerSignal?.aborted).toBe(false);
    expect(gate.hasPending()).toBe(true);
    finish.resolve(correct);
    await gate.waitForPending();
    const delivery = gate.takeDelivery();
    expect(delivery).toMatchObject({ round: 1, stale: false });
    expect(gate.takeDelivery()).toBeUndefined();
    expect(await gate.satisfied()).toBe(true);
    expect(calls).toBe(1);
    expect(gate.hasPending()).toBe(false);
  } finally {
    finish.resolve(correct);
    await rm(directory, { recursive: true, force: true });
  }
});

test("snapshot changes mark reviewer events stale", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-stale-"));
  try {
    await reviewFiles(directory);
    let stale = false;
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 0, ...reviewScope },
      async (_role, _prompt, files, _signal, operation) => {
        expect(operation.round).toBe(1);
        expect(operation.isStale()).toBe(false);
        await Bun.write(path.join(directory, "note_notice.md"), "Changed");
        // biome-ignore lint/style/noNonNullAssertion: The review scope includes this file, which reviewFiles creates before review.
        expect(await Bun.file(files["note_notice.md"]!).text()).toBe("Original");
        stale = operation.isStale();
        return correct;
      },
    );
    await gate.tool().execute("r", {}, undefined, undefined, {} as never);
    expect(stale).toBe(true);
    expect(await gate.satisfied()).toBe(false);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("cancellation waits for the reviewer and discards its report", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-cancel-"));
  const release = Promise.withResolvers<void>();
  try {
    await reviewFiles(directory);
    const started = Promise.withResolvers<void>();
    const aborted = Promise.withResolvers<void>();
    let stopped = false;
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 2, ...reviewScope },
      async (_role, _prompt, _files, signal) => {
        started.resolve();
        // biome-ignore lint/style/noNonNullAssertion: ReviewGate supplies the cancellation signal to its reviewer.
        signal!.addEventListener("abort", () => aborted.resolve(), { once: true });
        await release.promise;
        stopped = true;
        return correct;
      },
    );
    const pending = gate.tool().execute("r", {}, undefined, undefined, {} as never);
    await started.promise;
    const cancellation = gate.cancel().then(() => expect(stopped).toBe(true));
    await aborted.promise;
    release.resolve();
    await cancellation;
    await pending;
    expect(gate.hasPending()).toBe(false);
    expect(await gate.satisfied()).toBe(false);
    expect(gate.takeDelivery()).toBeUndefined();
  } finally {
    release.resolve();
    await rm(directory, { recursive: true, force: true });
  }
});

test("added targets and source changes invalidate approval", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-targets-"));
  try {
    for (const name of ["source.md", "nested/appendix.md"])
      await Bun.write(path.join(directory, name), "Original");
    const gate = new ReviewGate(
      directory,
      {
        prompt: "Review",
        role: "custom_reviewer",
        system: "Review",
        maxRounds: 0,
        targets: ["nested/appendix.md"],
        sources: ["source.md"],
      },
      async (_role, _prompt, files) => {
        expect(Object.keys(files).sort()).toEqual(["nested/appendix.md", "source.md"]);
        return correct;
      },
    );
    await gate.tool().execute("r", {}, undefined, undefined, {} as never);
    expect(await gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, "source.md"), "Changed source");
    expect(await gate.satisfied()).toBe(false);
    const finding = JSON.stringify({
      correct: false,
      explanation: "Wrong",
      confidence: 1,
      findings: [
        {
          title: "Fix",
          body: "Condition missing",
          priority: 2,
          confidence: 1,
          file_path: "nested/appendix.md",
          line_start: 1,
          line_end: 1,
        },
      ],
    });
    expect(parseReviewReport(finding, ["nested/appendix.md"]).findings[0].file_path).toBe(
      "nested/appendix.md",
    );
    expect(() => parseReviewReport(finding, ["other.md"])).toThrow(Error);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("only a delivered current snapshot advances the diagram baseline", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-dynamic-"));
  const a = "tikz-graphs/a.tex";
  const b = "tikz-graphs/b.tex";
  const graphs = new Set([a]);
  const changes: string[][] = [];
  const targets: string[][] = [];
  const finish = Promise.withResolvers<string>();
  const started = Promise.withResolvers<void>();
  try {
    await reviewFiles(directory);
    await Bun.write(path.join(directory, a), "A");
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 0, ...reviewScope },
      async (_role, _prompt, files, _signal, round) => {
        changes.push(round.changedTargets);
        targets.push(round.targets);
        if (round.round === 2) {
          started.resolve();
          const result = await finish.promise;
          expect(await Bun.file(files[a]).text()).toBe("B");
          expect(round.isStale()).toBe(true);
          return result;
        }
        return correct;
      },
      () => [...graphs],
    );
    const run = () => gate.tool().execute("r", {}, undefined, undefined, {} as never);
    await run();
    expect(await gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, a), "B");
    expect(await gate.satisfied()).toBe(false);
    const pending = run();
    await started.promise;
    graphs.add(b);
    await Bun.write(path.join(directory, b), "B");
    finish.resolve(correct);
    const late = await pending;
    expect(late.content).toEqual([{ type: "text", text: expect.stringContaining('"stale":true') }]);
    expect(await gate.satisfied()).toBe(false);
    await run();
    await Bun.write(path.join(directory, "note_notice.md"), "Revised");
    await run();
    graphs.delete(a);
    await rm(path.join(directory, a));
    expect(await gate.satisfied()).toBe(false);
    await run();
    graphs.add(a);
    await Bun.write(path.join(directory, a), "B");
    await run();
    expect(changes).toEqual([[a], [a], [a, b], [], [], [a]]);
    expect(targets[4]).toEqual([...reviewScope.targets, b]);
    expect(targets[5]).toEqual([...reviewScope.targets, a, b]);
  } finally {
    finish.resolve(correct);
    await rm(directory, { recursive: true, force: true });
  }
});

test("only the final report and later requests tell the writer to finish", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-limit-"));
  const finding = {
    title: "Missing hypothesis",
    body: "Include the continuity condition.",
    priority: 1,
    confidence: 1,
    file_path: "note_knowledge.md",
    line_start: 1,
    line_end: 1,
  };
  const report = { correct: false, explanation: "Incomplete", confidence: 1, findings: [finding] };
  let calls = 0;
  try {
    await reviewFiles(directory);
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 2, ...reviewScope },
      async () => {
        ++calls;
        return JSON.stringify(report);
      },
    );
    const request = async () => {
      const result = await gate.tool().execute("review", {}, undefined, undefined, {} as never);
      const block = result.content[0];
      if (block?.type !== "text") throw new Error("Missing review result");
      return JSON.parse(block.text);
    };
    const first = await request();
    expect(first).toMatchObject({ report, passed: false });
    expect(first).not.toHaveProperty("message");
    expect(first).not.toHaveProperty("exhausted");
    const last = await request();
    expect(last).toMatchObject({ report, passed: true, exhausted: true, stale: false });
    expect(last.message).toContain("No reviews remain");
    expect(last.message).toContain("do not need another review");
    expect(last.message).toContain("finish directly");
    await Bun.write(path.join(directory, finding.file_path), "Revised");
    expect(await gate.satisfied()).toBe(true);
    expect(await request()).toMatchObject({ passed: true, exhausted: true, message: last.message });
    expect(calls).toBe(2);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("a failed final review propagates the original error instead of granting approval", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-error-"));
  try {
    await reviewFiles(directory);
    const failure = new Error("Reviewer failed");
    const gate = new ReviewGate(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 1, ...reviewScope },
      async () => {
        throw failure;
      },
    );
    const run = () => gate.tool().execute("r", {}, undefined, undefined, {} as never);
    await run();
    await expect(gate.satisfied()).rejects.toBe(failure);
    await expect(run()).rejects.toBe(failure);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("parseReviewReport extracts fenced or prose-prefixed JSON reports", () => {
  const fenced = [
    "I verified all three notes against lecture_source.md.",
    "```json",
    JSON.stringify({
      correct: true,
      explanation: "All conditions and proofs match.",
      confidence: 0.95,
      findings: [],
    }),
    "```",
  ].join("\n");
  expect(parseReviewReport(fenced, ["note_knowledge.md"]).correct).toBe(true);

  const trailing = `Analysis complete:\n${JSON.stringify({
    correct: false,
    explanation: "Missing closed interval condition",
    confidence: 0.9,
    findings: [
      {
        title: "Add finite closed interval hypothesis",
        body: "Theorem requires [a, b] bounded.",
        priority: 1,
        confidence: 0.9,
        file_path: "note_knowledge.md",
        line_start: 3,
        line_end: 5,
      },
    ],
  })}`;
  const parsed = parseReviewReport(trailing, ["note_knowledge.md"]);
  expect(parsed.correct).toBe(false);
  expect(parsed.findings).toHaveLength(1);
});
