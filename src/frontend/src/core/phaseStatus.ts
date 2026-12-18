import type { PhaseDetail, StepDetail } from "../api/schemas";

export type ClassProcessingState = "running" | "pending" | "prepared" | "completed";

export const CLASS_PROCESSING_LABELS: Record<ClassProcessingState, string> = {
  running: "进行中",
  pending: "未开始",
  prepared: "预处理完成",
  completed: "已完成",
};

function allSteps(phase: PhaseDetail): StepDetail[] {
  return phase.groups.flatMap((group) => group.steps);
}

function isSttStep(id: string): boolean {
  return id === "stt" || id.startsWith("stt_");
}

function isVlmStep(id: string): boolean {
  return id === "vlm" || id === "live_vlm" || id.startsWith("vlm_");
}

function isChunkNoteStep(id: string): boolean {
  return id === "live_notes" || id.startsWith("chunk_note");
}

function stepRan(step: StepDetail): boolean {
  return step.state === "completed" && !step.error && !step.meta.skipped;
}

function serviceStepsRan(phase: PhaseDetail, meta: PhaseDetail["meta"]): boolean {
  const steps = allSteps(phase);
  const services = meta.services ?? [];
  const kinds: { name: string; match: (id: string) => boolean }[] = [
    { name: "stt", match: isSttStep },
    { name: "vlm", match: isVlmStep },
  ];
  for (const kind of kinds) {
    const matching = steps.filter((step) => kind.match(step.id));
    if (services.includes(kind.name) && matching.length === 0) return false;
    if (matching.some((step) => !stepRan(step))) return false;
  }
  const chunkSteps = steps.filter((step) => isChunkNoteStep(step.id));
  if (meta.chunks_enabled && chunkSteps.length === 0) return false;
  if (chunkSteps.some((step) => !stepRan(step))) return false;
  return true;
}

/**
 * True when a prepare phase genuinely ran to completion: every enabled
 * service (STT/VLM) and the optional chunk-note steps finished, with no
 * failure/cancellation coercion by the scheduler. Coerced completions
 * (failed or cancelled phases also read as "completed") never qualify.
 */
export function isPreparePhaseComplete(phase: PhaseDetail): boolean {
  if (phase.phase !== "prepare" || phase.state !== "completed") return false;
  const meta = phase.meta;
  if (meta.failed || meta.cancelled || meta.error || meta.initialization?.error) {
    return false;
  }
  if (typeof meta.prepared === "boolean") {
    return meta.prepared;
  }
  if (allSteps(phase).some((step) => step.error)) return false;
  return serviceStepsRan(phase, meta);
}

export function hasCompletedNote(phases: readonly PhaseDetail[], classId: string): boolean {
  return phases.some(
    (phase) =>
      phase.scope.kind === "class" &&
      phase.scope.id === classId &&
      phase.phase === "note" &&
      phase.state === "completed",
  );
}

/**
 * The single derived display state for a class. The only label beyond the
 * pre-existing running/pending/completed model is "prepared" （预处理完成）,
 * shown exactly when the prepare phase completed for real and no final
 * note has completed yet.
 */
export function classProcessingState(
  phases: readonly PhaseDetail[],
  classId: string,
): ClassProcessingState | undefined {
  const relevant = phases.filter(
    (phase) => phase.scope.kind === "class" && phase.scope.id === classId,
  );
  if (relevant.length === 0) return undefined;
  if (relevant.some((phase) => phase.state === "running")) return "running";
  if (hasCompletedNote(relevant, classId)) return "completed";
  const prepare = relevant.find((phase) => phase.phase === "prepare");
  if (prepare && isPreparePhaseComplete(prepare)) return "prepared";
  if (relevant.some((phase) => phase.state === "pending")) return "pending";
  return "completed";
}
