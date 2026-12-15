import { expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { parseReviewReport, ReviewGate, type ReviewOptions, type ReviewRound } from "./review";
import { ChildKind, SubagentGroup } from "./subagents";
import { Workspace } from "./workspace";

function fixture(
  cwd: string,
  options: ReviewOptions,
  review: (
    role: string,
    prompt: string,
    files: Record<string, string>,
    signal: AbortSignal,
    operation: ReviewRound,
  ) => Promise<string>,
  listTargets?: () => string[],
) {
  const gate = new ReviewGate(new Workspace(cwd), options, listTargets);
  const group = new SubagentGroup({
    role: options.sceneId ? "manim_editor" : "note_writer",
    limit: 0,
    review: gate,
    messages: () => [],
    closeChild: async () => {},
    async runChild(child, signal) {
      if (child.kind !== ChildKind.REVIEW) throw new Error();
      return {
        final_message: await review(
          options.role,
          child.instruction,
          child.operation.files,
          signal,
          child.operation,
        ),
      };
    },
  });
  async function request(message?: string) {
    const receipt = await group.requestReview(message);
    if (!("round" in receipt)) return receipt;
    return group.wait();
  }
  return { gate, group, request };
}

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
    const { gate, request } = fixture(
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
    expect(gate.satisfied()).toBe(false);
    expect(await request()).toMatchObject({
      passed: false,
      output: { correct: false, findings: [{ priority: 2 }] },
    });
    expect(gate.satisfied()).toBe(false);
    await Bun.write(path.join(directory, "note_knowledge.md"), "Corrected");
    // A writer's final reply does not change the gate.
    expect(gate.satisfied()).toBe(false);
    fail = false;
    await request("Restored the source condition. Recheck the theorem.");
    expect(gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, "note_notice.md"), "Changed after passing");
    expect(gate.satisfied()).toBe(false);
    await request();
    expect(gate.satisfied()).toBe(true);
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
    const { gate, group } = fixture(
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
    const accepted = group.requestReview("first");
    const duplicate = group.requestReview("second");
    expect(await accepted).toEqual({ id: "review", round: 1 });
    expect(await duplicate).toEqual(await accepted);
    await started.promise;
    const pending = group.wait(abort.signal);
    abort.abort();
    expect(await pending).toBeUndefined();
    expect(reviewerSignal?.aborted).toBe(false);
    expect(group.hasPending()).toBe(true);
    finish.resolve(correct);
    await group.waitForPending();
    expect(await group.requestReview()).toEqual(await accepted);
    expect(group.read("agent://review/correct")).toBe("true");
    expect(gate.satisfied()).toBe(false);
    const delivery = group.take();
    expect(delivery).toMatchObject({ run: 1, stale: false });
    expect(group.take()).toBeUndefined();
    expect(gate.satisfied()).toBe(true);
    expect(calls).toBe(1);
    expect(group.hasPending()).toBe(false);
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
    const { gate, request } = fixture(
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
    await request();
    expect(stale).toBe(true);
    expect(gate.satisfied()).toBe(false);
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
    const { gate, group, request } = fixture(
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
    const pending = request();
    await started.promise;
    const cancellation = group.close().then(() => expect(stopped).toBe(true));
    await aborted.promise;
    release.resolve();
    await cancellation;
    await pending;
    expect(group.hasPending()).toBe(false);
    expect(gate.satisfied()).toBe(false);
    expect(group.take()).toBeUndefined();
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
    const { gate, request } = fixture(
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
    await request();
    expect(gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, "source.md"), "Changed source");
    expect(gate.satisfied()).toBe(false);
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
    const { gate, request } = fixture(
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

    await request();
    expect(gate.satisfied()).toBe(true);
    await Bun.write(path.join(directory, a), "B");
    expect(gate.satisfied()).toBe(false);
    const pending = request();
    await started.promise;
    graphs.add(b);
    await Bun.write(path.join(directory, b), "B");
    finish.resolve(correct);
    const late = await pending;
    expect(late).toMatchObject({ stale: true });
    expect(gate.satisfied()).toBe(false);
    await request();
    await Bun.write(path.join(directory, "note_notice.md"), "Revised");
    await request();
    graphs.delete(a);
    await rm(path.join(directory, a));
    expect(gate.satisfied()).toBe(false);
    await request();
    graphs.add(a);
    await Bun.write(path.join(directory, a), "B");
    await request();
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
    const { gate, request } = fixture(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 2, ...reviewScope },
      async () => {
        ++calls;
        return JSON.stringify(report);
      },
    );
    const first = await request();
    expect(first).toMatchObject({ output: report, passed: false });
    expect(first).not.toHaveProperty("message");
    expect(first).not.toHaveProperty("exhausted");
    const last = await request();
    expect(last).toMatchObject({ output: report, passed: true, exhausted: true, stale: false });
    expect(last).toHaveProperty("message", expect.any(String));
    await Bun.write(path.join(directory, finding.file_path), "Revised");
    expect(gate.satisfied()).toBe(true);
    expect(await request()).toMatchObject({
      passed: true,
      exhausted: true,
      message: expect.any(String),
    });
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
    const { gate, request } = fixture(
      directory,
      { prompt: "Review", system: "Review", maxRounds: 1, ...reviewScope },
      async () => {
        throw failure;
      },
    );

    await request();
    expect(() => gate.satisfied()).toThrow(failure);
    await expect(request()).rejects.toBe(failure);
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

const sceneOptions = {
  role: "manim_review",
  sceneId: "C02",
  targets: ["scene.py", "timing.md"],
  sources: ["brief.md"],
  prompt: "Review",
  system: "Review",
  maxRounds: 0,
};
const sceneFinding = {
  title: "Width",
  body: "Use a narrower line",
  priority: 1,
  confidence: 0.9,
  file_path: "scene.py",
  line_start: 2,
  line_end: 3,
  section_id: "S02",
  timestamp_ms: 0,
  category: "visual",
} as const;
const editReport = {
  scene_id: "C02",
  correct: false,
  route: "edit" as const,
  confidence: 1,
  explanation: "Clipped",
  findings: [sceneFinding],
  limits: "Frame at 0 ms",
};

test("scene reports require a consistent route and precise review locations", () => {
  const parse = (report: object) =>
    parseReviewReport(JSON.stringify(report), [...sceneOptions.targets, "brief.md"], "C02");
  expect(parse(editReport)).toEqual(editReport);
  const replan = {
    ...editReport,
    route: "replan",
    findings: [
      {
        ...sceneFinding,
        category: "math",
        file_path: "timing.md",
        section_id: null,
        timestamp_ms: null,
      },
    ],
  };
  expect(parse(replan)).toEqual(replan);
  for (const change of [
    { scene_id: "C01" },
    { confidence: -1 },
    { route: "other" },
    { limits: undefined },
    { correct: true },
    { correct: true, route: "pass" },
    { route: "pass", findings: [] },
    { route: "replan" },
    {
      route: "replan",
      findings: [sceneFinding, { ...sceneFinding, category: "math", priority: 2 }],
    },
    { findings: [] },
  ])
    expect(() => parse({ ...editReport, ...change })).toThrow();
  for (const change of [
    { file_path: "brief.md" },
    { line_start: 0 },
    { line_end: 1 },
    { priority: 2 },
    { priority: -1 },
    { confidence: 1.01 },
    { section_id: "S1" },
    { section_id: "C01" },
    { section_id: undefined },
    { timestamp_ms: undefined },
    { timestamp_ms: -1 },
    { timestamp_ms: 0.1 },
    { category: "unknown" },
  ])
    expect(() => parse({ ...editReport, findings: [{ ...sceneFinding, ...change }] })).toThrow();
});

test.each([false, true])("scene review has one recipient (interrupted=%s)", async (interrupted) => {
  const directory = await mkdtemp(path.join(tmpdir(), "scene-review-"));
  const release = Promise.withResolvers<void>();
  try {
    for (const file of [...sceneOptions.targets, ...sceneOptions.sources])
      await Bun.write(path.join(directory, file), "A");
    const { group, gate } = fixture(directory, sceneOptions, async () => {
      await release.promise;
      return JSON.stringify(editReport);
    });
    const tool = group.tools("main").find((item) => item.name === "request_review");
    if (!tool) throw new Error("Missing request_review");
    const abort = new AbortController();
    const first = tool.execute("first", {}, abort.signal, undefined, {} as never);
    const duplicate = await tool.execute("dup", {}, undefined, undefined, {} as never);
    const receipt = { id: "review", round: 1 };
    expect(duplicate.content).toEqual([{ type: "text", text: JSON.stringify(receipt) }]);
    if (interrupted) abort.abort();
    release.resolve();
    await group.waitForReview();
    const block = (await first).content[0];
    if (block.type !== "text") throw new Error("Missing result");
    const returned = JSON.parse(block.text);
    if (interrupted) {
      expect(returned).toEqual(receipt);
      expect(gate.sceneResult()).toBeUndefined();
    }
    expect(interrupted ? group.take() : returned).toMatchObject({
      run: 1,
      passed: false,
      output: editReport,
    });
    expect(group.take()).toBeUndefined();
    expect(gate.sceneResult()).toEqual({
      round: 1,
      stale: false,
      exhausted: false,
      report: editReport,
    });
    expect(gate.satisfied()).toBe(false);
    await group.close();
  } finally {
    release.resolve();
    await rm(directory, { recursive: true, force: true });
  }
});

test("snapshot failure does not cost a round", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-retry-"));
  try {
    const { gate, group } = fixture(
      directory,
      { prompt: "", system: "", maxRounds: 1, ...reviewScope },
      async () => correct,
    );
    await expect(group.requestReview()).rejects.toBeInstanceOf(Error);
    expect(group.hasPending()).toBe(false);
    expect(gate.exhausted()).toBe(false);
    await reviewFiles(directory);
    expect(await group.requestReview()).toEqual({ id: "review", round: 1 });
    expect(await group.wait()).toMatchObject({ run: 1, passed: true });
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("inspection does not commit the diagram baseline", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "review-read-"));
  try {
    await reviewFiles(directory);
    let committed = 0;
    const report = { correct: true, explanation: "x".repeat(100000), confidence: 1, findings: [] };
    const { gate, group } = fixture(
      directory,
      { prompt: "", system: "", maxRounds: 0, ...reviewScope },
      async (_, _prompt, _files, _signal, operation) => {
        operation.onCurrent = () => {
          ++committed;
        };
        return JSON.stringify(report);
      },
    );
    await group.requestReview();
    await group.waitForPending();
    expect(group.read("agent://review/explanation?run=1")).toBe(report.explanation);
    await Bun.write(path.join(directory, "note_notice.md"), "changed");
    expect(group.take()).toMatchObject({
      url: "agent://review?run=1",
      correct: true,
      findings: 0,
      passed: false,
      stale: true,
    });
    expect(committed).toBe(0);
    expect(gate.satisfied()).toBe(false);
    await group.requestReview();
    expect(await group.wait()).toMatchObject({ run: 2, passed: true });
    expect(committed).toBe(1);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
