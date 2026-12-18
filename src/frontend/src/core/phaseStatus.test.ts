import { describe, expect, test } from "bun:test";
import type { PhaseDetail, StepDetail } from "../api/schemas";
import { classProcessingState, isPreparePhaseComplete } from "./phaseStatus.ts";

function step(id: string, overrides: Partial<StepDetail> = {}): StepDetail {
  return {
    id,
    state: "completed",
    error: null,
    quota: {},
    reads: [],
    writes: [],
    meta: {},
    ...overrides,
  };
}

function phase(
  name: string,
  overrides: Partial<PhaseDetail> = {},
  steps: StepDetail[] = [],
): PhaseDetail {
  return {
    user_id: "u1",
    scope: { kind: "class", id: "cls-1" },
    phase: name,
    class_id: "cls-1",
    state: "completed",
    depends_on: [],
    groups: [{ id: "g", state: "completed", steps }],
    meta: { services: ["stt", "vlm"], chunks_enabled: true },
    ...overrides,
  } as PhaseDetail;
}

const doneSteps = [step("stt_0000"), step("vlm_0000"), step("chunk_note_0000")];

describe("classProcessingState", () => {
  test("prepare genuinely complete without a final note is 预处理完成", () => {
    const prepare = phase("prepare", {}, doneSteps);
    expect(isPreparePhaseComplete(prepare)).toBe(true);
    expect(classProcessingState([prepare], "cls-1")).toBe("prepared");
  });

  test("a completed final note wins over prepared", () => {
    const prepare = phase("prepare", {}, doneSteps);
    const note = phase("note");
    expect(classProcessingState([prepare, note], "cls-1")).toBe("completed");
  });

  test("failed or cancelled prepare never reads as prepared", () => {
    for (const meta of [
      { failed: true },
      { cancelled: true },
      { initialization: { state: "completed" as const, error: "boom" } },
    ]) {
      const prepare = phase("prepare", { meta: { ...phase("prepare").meta, ...meta } }, doneSteps);
      expect(isPreparePhaseComplete(prepare)).toBe(false);
      expect(classProcessingState([prepare], "cls-1")).toBe("completed");
    }
    const errored = phase("prepare", {}, [step("stt_0000", { error: "x" }), ...doneSteps.slice(1)]);
    expect(isPreparePhaseComplete(errored)).toBe(false);
  });

  test("running wins, chunk steps are required when enabled", () => {
    const prepare = phase("prepare", {}, doneSteps);
    const note = phase("note", { state: "running" });
    expect(classProcessingState([prepare, note], "cls-1")).toBe("running");
    const noChunks = phase("prepare", {}, doneSteps.slice(0, 2));
    expect(isPreparePhaseComplete(noChunks)).toBe(false);
    const chunksOff = phase(
      "prepare",
      { meta: { services: ["stt", "vlm"], chunks_enabled: false } },
      doneSteps.slice(0, 2),
    );
    expect(isPreparePhaseComplete(chunksOff)).toBe(true);
  });

  test("live-mode step ids and absent services are vacuously complete", () => {
    const live = phase("prepare", {}, [step("stt"), step("live_vlm"), step("live_notes")]);
    expect(isPreparePhaseComplete(live)).toBe(true);
    const visualOnly = phase("prepare", { meta: { services: ["vlm"] } }, [step("vlm_0000")]);
    expect(isPreparePhaseComplete(visualOnly)).toBe(true);
    const noStepsForService = phase("prepare", {}, [step("vlm_0000")]);
    expect(isPreparePhaseComplete(noStepsForService)).toBe(false);
  });

  test("compacted prepare phases rely on meta.prepared when groups are empty", () => {
    const compactedTrue = phase("prepare", {
      groups: [],
      meta: { services: ["stt", "vlm"], chunks_enabled: true, prepared: true },
    });
    expect(isPreparePhaseComplete(compactedTrue)).toBe(true);
    expect(classProcessingState([compactedTrue], "cls-1")).toBe("prepared");

    const compactedFalse = phase("prepare", {
      groups: [],
      meta: { services: ["stt", "vlm"], chunks_enabled: true, prepared: false },
    });
    expect(isPreparePhaseComplete(compactedFalse)).toBe(false);
    expect(classProcessingState([compactedFalse], "cls-1")).toBe("completed");
  });
});
