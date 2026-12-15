<script setup lang="ts">
import { ArrowDown, ArrowUp, ChevronDown, Clock, X } from "@lucide/vue";
import { computed, ref } from "vue";
import { requestJson } from "../../api/client";
import type {
  BoardEntry,
  PhaseDetail,
  PhaseKey,
  ReorderPhasesRequest,
  StepDetail,
  StepGroupDetail,
  SttFeedResponse,
  TranscriptSegment,
  VlmFeedResponse,
} from "../../api/schemas";
import AgentLogButton from "../../components/AgentLogButton.vue";
import AppButton from "../../components/AppButton.vue";
import AppProgress from "../../components/AppProgress.vue";
import { formatMediaError } from "../../core/mediaErrors";
import { hasCompletedNote, isPreparePhaseComplete } from "../../core/phaseStatus";
import { useViewUpdates } from "../../core/viewUpdates";
import { appStore, matchesPhase, phaseId, phaseKind, scopeDisplayName } from "../../stores/app";

const state = computed(() => appStore.state.schedulerState);
const error = ref("");
const busy = ref(false);
const expandedBuckets = ref(new Set<string>());
const sttFeeds = ref<Record<string, TranscriptSegment[]>>({});
const vlmFeeds = ref<Record<string, BoardEntry[]>>({});
const feedLoading = ref(new Set<string>());

const stateLabels: Record<string, string> = {
  pending: "未开始",
  running: "进行中",
  completed: "已完成",
};
function phaseStateLabel(phase: PhaseDetail): string {
  if (phase.meta.cancelled) return "已取消";
  if (
    phase.phase === "prepare" &&
    phase.scope.kind === "class" &&
    isPreparePhaseComplete(phase) &&
    !hasCompletedNote(appStore.state.schedulerState.phases, phase.scope.id)
  ) {
    return "预处理完成";
  }
  return stateLabels[phase.state] || phase.state;
}

function phaseScopeLabel(phase: PhaseDetail): string {
  const kind = phaseKind(phase);
  const id = phaseId(phase);
  if (kind === "course") {
    return String(phase.meta.course_name || "") || scopeDisplayName("course", id);
  }
  return scopeDisplayName("class", id, String(phase.meta.title || ""));
}

type BucketId = "download" | "audio" | "stt" | "video" | "vlm" | "chunk_note";

interface BucketDef {
  id: BucketId;
  label: string;
}

const BUCKET_DEFS: readonly BucketDef[] = [
  { id: "download", label: "下载媒体 (download)" },
  { id: "audio", label: "音频提取 (audio)" },
  { id: "stt", label: "语音转写 (stt)" },
  { id: "video", label: "视频抽帧 (video)" },
  { id: "vlm", label: "板书识别 (vlm)" },
  { id: "chunk_note", label: "分段笔记 (chunk_note)" },
];

interface StepBucket {
  key: string;
  id: BucketId;
  label: string;
  steps: StepDetail[];
  completed: number;
  running: number;
  failed: number;
  total: number;
}

function stepLabel(step: StepDetail): string {
  const status = step.meta.skipped ? "已跳过" : stateLabels[step.state] || step.state;
  return `${step.meta.title || step.id}（${status}）`;
}

const phases = computed(() =>
  state.value.phase_order
    .map((key) => state.value.phases.find((phase) => matchesPhase(phase, key)))
    .filter((phase): phase is PhaseDetail => phase !== undefined)
    .concat(state.value.phases.filter((phase) => phase.state === "completed")),
);

function phaseDomKey(phase: PhaseDetail): string {
  return `${phaseKind(phase)}:${phaseId(phase)}/${phase.phase}`;
}

function classifyStepBucket(stepId: string): BucketId | null {
  if (stepId.startsWith("download_")) return "download";
  if (stepId.startsWith("audio_")) return "audio";
  if (stepId.startsWith("stt_") || stepId === "stt") return "stt";
  if (stepId.startsWith("video_")) return "video";
  if (stepId.startsWith("vlm_") || stepId === "live_vlm") return "vlm";
  if (stepId.startsWith("chunk_note_")) return "chunk_note";
  return null;
}

function sortSteps(steps: StepDetail[]): StepDetail[] {
  return [...steps].sort((a, b) => {
    const aStart = typeof a.meta.start === "number" ? a.meta.start : Number.MAX_SAFE_INTEGER;
    const bStart = typeof b.meta.start === "number" ? b.meta.start : Number.MAX_SAFE_INTEGER;
    return aStart - bStart || a.id.localeCompare(b.id);
  });
}

function buildPhaseLayout(phase: PhaseDetail): {
  buckets: StepBucket[];
  otherGroups: StepGroupDetail[];
} {
  if (phase.phase !== "prepare") {
    return { buckets: [], otherGroups: phase.groups };
  }
  const byBucket = new Map<BucketId, StepDetail[]>();
  const otherGroups: StepGroupDetail[] = [];
  for (const group of phase.groups) {
    const remaining: StepDetail[] = [];
    for (const step of group.steps) {
      const bucketId = classifyStepBucket(step.id);
      if (bucketId) {
        const list = byBucket.get(bucketId) ?? [];
        list.push(step);
        byBucket.set(bucketId, list);
      } else {
        remaining.push(step);
      }
    }
    if (remaining.length) {
      otherGroups.push({ ...group, steps: remaining });
    }
  }
  const pKey = phaseDomKey(phase);
  const buckets: StepBucket[] = [];
  for (const def of BUCKET_DEFS) {
    const steps = byBucket.get(def.id);
    if (!steps?.length) continue;
    const sorted = sortSteps(steps);
    buckets.push({
      key: `${pKey}:${def.id}`,
      id: def.id,
      label: def.label,
      steps: sorted,
      completed: sorted.filter((s) => s.state === "completed").length,
      running: sorted.filter((s) => s.state === "running").length,
      failed: sorted.filter((s) => Boolean(s.error)).length,
      total: sorted.length,
    });
  }
  return { buckets, otherGroups };
}

function formatClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return [hrs, mins, secs].map((v) => String(v).padStart(2, "0")).join(":");
  }
  return [mins, secs].map((v) => String(v).padStart(2, "0")).join(":");
}

function stepTimeRange(step: StepDetail): string {
  if (typeof step.meta.start !== "number") return "";
  const start = formatClock(step.meta.start);
  const end = typeof step.meta.end === "number" ? formatClock(step.meta.end) : "…";
  return `${start} – ${end}`;
}
function canReadFeed(kind: "stt" | "vlm"): boolean {
  return appStore.can(kind === "stt" ? "stt.transcript.read" : "vlm.board.read");
}
async function fetchFeed(classId: string, kind: "stt" | "vlm"): Promise<void> {
  if (!appStore.can("scheduler.state.read")) return;
  if (!canReadFeed(kind)) return;
  if (!classId) return;
  const fKey = `${kind}:${classId}`;
  if (feedLoading.value.has(fKey)) return;
  feedLoading.value.add(fKey);
  try {
    if (kind === "stt") {
      const res = await requestJson<SttFeedResponse>(
        "GET",
        `/api/stt/${encodeURIComponent(classId)}`,
      );
      sttFeeds.value[classId] = res.entries ?? res.items ?? [];
    } else {
      const res = await requestJson<VlmFeedResponse>(
        "GET",
        `/api/vlm/${encodeURIComponent(classId)}`,
      );
      vlmFeeds.value[classId] = res.entries ?? res.items ?? [];
    }
  } catch {
    /* Feed may not be populated yet while pending. */
  } finally {
    feedLoading.value.delete(fKey);
  }
}

function toggleBucket(phase: PhaseDetail, bucket: StepBucket): void {
  if (expandedBuckets.value.has(bucket.key)) {
    expandedBuckets.value.delete(bucket.key);
    return;
  }
  expandedBuckets.value.add(bucket.key);
  if (bucket.id === "stt" || bucket.id === "vlm") {
    void fetchFeed(phaseId(phase), bucket.id);
  }
}

function stepOutputEntries(
  classId: string,
  bucketId: BucketId,
  step: StepDetail,
): { start: number; end: number; text: string }[] {
  if (bucketId !== "stt" && bucketId !== "vlm") return [];
  if (!canReadFeed(bucketId)) return [];
  const entries =
    bucketId === "stt" ? (sttFeeds.value[classId] ?? []) : (vlmFeeds.value[classId] ?? []);
  if (!entries.length) return [];
  if (bucketId === "vlm") {
    const byStep = (entries as BoardEntry[]).filter((entry) => entry.step_id === step.id);
    if (byStep.length) return byStep;
  }
  if (typeof step.meta.start === "number") {
    const start = step.meta.start;
    const end = typeof step.meta.end === "number" ? step.meta.end : Number.POSITIVE_INFINITY;
    return entries.filter((entry) => entry.end > start && entry.start < end);
  }
  if (step.id === "stt" || step.id === "live_vlm") {
    return entries;
  }
  return [];
}

async function reorder(index: number, offset: number) {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.queue.reorder")) return;
  const next = [...state.value.phase_order];
  const target = index + offset;
  if (target < 0 || target >= next.length || busy.value) return;
  [next[index], next[target]] = [next[target] as PhaseKey, next[index] as PhaseKey];
  await mutate("POST", "/api/scheduler/phases/reorder", {
    order: next.map(({ scope, phase }) => ({ scope, phase })),
  });
}

async function cancel(phase: PhaseDetail) {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.phase.cancel")) return;
  await mutate(
    "POST",
    `/api/scheduler/scopes/${phaseKind(phase)}/${encodeURIComponent(phaseId(phase))}/phases/${encodeURIComponent(phase.phase)}/cancel`,
  );
}

async function mutate(method: string, path: string, body?: ReorderPhasesRequest) {
  if (busy.value) return;
  busy.value = true;
  try {
    await requestJson(method, path, body);
    if (!appStore.can("scheduler.state.read")) return;
    await appStore.refreshScheduler();
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

async function refreshFeedsForExpanded(targetClassId?: string): Promise<void> {
  const tasks: Promise<void>[] = [];
  for (const key of expandedBuckets.value) {
    const kind = key.endsWith(":stt") ? "stt" : key.endsWith(":vlm") ? "vlm" : null;
    if (!kind) continue;
    const match = key.match(/^class:([^/]+)\//);
    const cid = match?.[1];
    if (!cid || (targetClassId && cid !== targetClassId)) continue;
    tasks.push(fetchFeed(cid, kind));
  }
  await Promise.all(tasks);
}

const pendingFeedClasses = new Set<string>();

useViewUpdates(
  async () => {
    if (!appStore.can("scheduler.state.read")) return;
    try {
      await appStore.refreshScheduler();
      error.value = "";
      if (pendingFeedClasses.size) {
        const targets = [...pendingFeedClasses];
        pendingFeedClasses.clear();
        await Promise.all(targets.map((cid) => refreshFeedsForExpanded(cid)));
      } else {
        await refreshFeedsForExpanded();
      }
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : String(cause);
    }
  },
  (event) => {
    if (event.type === "stt.updated" || event.type === "vlm.updated") {
      if (event.payload.class_id) pendingFeedClasses.add(event.payload.class_id);
      return true;
    }
    return event.type === "scheduler.updated";
  },
);
</script>

<template>
  <main v-if="appStore.can('scheduler.state.read')" class="queue-page">
    <h1>任务队列</h1>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section aria-label="资源池状态" class="pools">
      <h2>资源池</h2>
      <p v-if="!state.pools.length">没有资源池状态．</p>
      <div v-for="pool in state.pools" :key="pool.id" class="pool">
        <strong>{{ pool.title || pool.id }}</strong><span>{{ pool.used }} / {{ pool.limit }}</span>
        <AppProgress
          class="pool-progress"
          :max="pool.limit || 1"
          :value="pool.used"
          :aria-label="`${pool.title || pool.id} 使用量`"
        />
      </div>
    </section>
    <section aria-label="任务阶段" class="phases">
      <h2>阶段</h2>
      <p v-if="!phases.length">暂无任务．选择课次或课程后开始处理．</p>
      <article v-for="(phase, index) in phases" :key="phaseDomKey(phase)" class="phase">
        <header>
          <div>
            <strong>{{ phase.meta.title || phase.phase }}</strong
            ><small
              >{{ phaseKind(phase) === "course" ? "课程" : "课次" }}：{{ phaseScopeLabel(phase) }}，状态：{{
                phaseStateLabel(phase)
              }}</small
            >
          </div>
          <div class="actions">
            <AppButton
              v-if="appStore.can('scheduler.queue.reorder')"
              type="button"
              :disabled="busy || phase.state === 'completed' || index === 0"
              variant="secondary"
              :icon="ArrowUp"
              icon-only
              aria-label="上移阶段"
              title="上移阶段"
              @click="reorder(index, -1)"
            /><AppButton
              v-if="appStore.can('scheduler.queue.reorder')"
              type="button"
              :disabled="
                busy || phase.state === 'completed' || index >= state.phase_order.length - 1
              "
              variant="secondary"
              :icon="ArrowDown"
              icon-only
              aria-label="下移阶段"
              title="下移阶段"
              @click="reorder(index, 1)"
            /><AppButton
              v-if="appStore.can('scheduler.phase.cancel')"
              type="button"
              :disabled="busy || phase.state === 'completed'"
              :icon="X"
              variant="secondary"
              @click="cancel(phase)"
            >
              取消
            </AppButton>
          </div>
        </header>

        <p v-if="phase.meta.initialization?.error" class="error">
          {{ formatMediaError(phase.meta.initialization.error) }}
        </p>

        <div v-if="buildPhaseLayout(phase).buckets.length" class="bucket-list">
          <section
            v-for="bucket in buildPhaseLayout(phase).buckets"
            :key="bucket.key"
            class="bucket-card"
            :data-bucket-id="bucket.id"
          >
            <button
              type="button"
              class="bucket-header"
              :aria-expanded="expandedBuckets.has(bucket.key)"
              :data-testid="`bucket-toggle-${bucket.id}`"
              @click="toggleBucket(phase, bucket)"
            >
              <ChevronDown
                class="bucket-caret"
                :class="{ expanded: expandedBuckets.has(bucket.key) }"
                :size="15"
                aria-hidden="true"
              />
              <strong class="bucket-title">{{ bucket.label }}</strong>
              <span class="bucket-counts">
                已完成 {{ bucket.completed }}/{{ bucket.total }}
                <template v-if="bucket.running"> · 进行中 {{ bucket.running }}</template>
                <template v-if="bucket.failed"> · 失败 {{ bucket.failed }}</template>
              </span>
              <AppProgress
                class="bucket-progress"
                :max="bucket.total || 1"
                :value="bucket.completed"
                :aria-label="`${bucket.label} 进度`"
              />
            </button>

            <ul v-if="expandedBuckets.has(bucket.key)" class="bucket-steps">
              <li
                v-for="step in bucket.steps"
                :key="step.id"
                class="bucket-step"
                :class="`is-${step.state}`"
              >
                <div class="step-row">
                  <template
                    v-for="session in [
                      appStore.logSession(phaseId(phase), phase.phase, step.id, phaseKind(phase)),
                    ]"
                    :key="session?.session_id"
                  >
                    <AgentLogButton
                      v-if="appStore.can('agent.log.read') && session"
                      :session="session"
                    >
                      {{ step.meta.title || step.id }}
                    </AgentLogButton>
                    <strong v-else class="step-name">{{ step.meta.title || step.id }}</strong>
                  </template>
                  <span v-if="stepTimeRange(step)" class="step-time">
                    <Clock :size="12" aria-hidden="true" />
                    {{ stepTimeRange(step) }}
                  </span>
                  <span class="step-state">
                    {{ step.meta.skipped ? "已跳过" : stateLabels[step.state] || step.state }}
                  </span>
                </div>
                <p v-if="step.error" class="error">{{ formatMediaError(step.error) }}</p>
                <div
                  v-if="
                    (bucket.id === 'stt' || bucket.id === 'vlm') &&
                    stepOutputEntries(phaseId(phase), bucket.id, step).length
                  "
                  class="step-feed-output"
                  data-testid="step-feed-output"
                >
                  <div
                    v-for="(entry, eIdx) in stepOutputEntries(phaseId(phase), bucket.id, step)"
                    :key="`${step.id}:${eIdx}`"
                    class="feed-line"
                  >
                    <span class="feed-ts"
                      >[{{ formatClock(entry.start) }}–{{ formatClock(entry.end) }}]</span
                    >
                    <span class="feed-text">{{ entry.text }}</span>
                  </div>
                </div>
                <p
                  v-else-if="
                    (bucket.id === 'stt' || bucket.id === 'vlm') &&
                    canReadFeed(bucket.id) &&
                    step.state === 'completed'
                  "
                  class="step-feed-empty"
                >
                  {{
                    feedLoading.has(`${bucket.id}:${phaseId(phase)}`)
                      ? "正在加载识别文字…"
                      : "暂无识别文字输出．"
                  }}
                </p>
              </li>
            </ul>
          </section>
        </div>

        <ul v-if="buildPhaseLayout(phase).otherGroups.length" class="other-groups">
          <li v-for="group in buildPhaseLayout(phase).otherGroups" :key="group.id">
            <span>{{ group.id }}（{{ stateLabels[group.state] || group.state }}）</span>
            <ul>
              <li v-for="step in group.steps" :key="step.id">
                <template
                  v-for="session in [
                    appStore.logSession(phaseId(phase), phase.phase, step.id, phaseKind(phase)),
                  ]"
                  :key="session?.session_id"
                >
                  <AgentLogButton
                    v-if="appStore.can('agent.log.read') && session"
                    :session="session"
                  >
                    {{ stepLabel(step) }}
                  </AgentLogButton>
                  <span v-else>{{ stepLabel(step) }}</span>
                </template>
                <span v-if="step.error" class="error">{{ formatMediaError(step.error) }}</span>
              </li>
            </ul>
          </li>
        </ul>
      </article>
    </section>
  </main>
</template>

<style scoped>
.queue-page {
  padding: 0.8rem;
  min-width: 0;
}
h1 {
  font-size: 1.15rem;
}
h2 {
  font-size: 1rem;
}
.pools,
.phases {
  display: grid;
  gap: 0.65rem;
  margin-bottom: 1rem;
}
.pool {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 0.4rem;
}
.pool-progress {
  grid-column: 1 / -1;
}
.phase {
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  overflow-wrap: anywhere;
}
.phase header,
.actions {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.phase header {
  justify-content: space-between;
}
.phase small {
  display: block;
  color: var(--muted);
  margin-top: 0.25rem;
}
.bucket-list {
  display: grid;
  gap: 0.5rem;
  margin-top: 0.65rem;
}
.bucket-card {
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--layer, var(--surface));
  overflow: hidden;
}
.bucket-header {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 0.45rem;
  width: 100%;
  padding: 0.55rem 0.7rem;
  border: 0;
  background: transparent;
  color: var(--fg);
  font-size: 0.85rem;
  text-align: left;
  cursor: pointer;
}
.bucket-header:hover {
  background: var(--hover);
}
.bucket-caret {
  color: var(--muted);
  transition: transform 150ms ease;
}
.bucket-caret.expanded {
  transform: rotate(180deg);
}
.bucket-title {
  font-weight: 600;
}
.bucket-counts {
  color: var(--muted);
  font-size: 0.76rem;
}
.bucket-progress {
  grid-column: 1 / -1;
}
.bucket-steps {
  list-style: none;
  margin: 0;
  padding: 0.4rem 0.7rem 0.65rem;
  border-top: 1px solid var(--border-subtle);
  display: grid;
  gap: 0.45rem;
}
.bucket-step {
  padding: 0.45rem 0.55rem;
  border: 1px solid var(--border-subtle);
  border-radius: 0.4rem;
  background: var(--surface);
  font-size: 0.8rem;
}
.step-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.step-name {
  font-weight: 600;
}
.step-time {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  color: var(--muted);
  font-size: 0.74rem;
}
.step-state {
  margin-left: auto;
  padding: 0.1rem 0.42rem;
  border-radius: 999px;
  font-size: 0.72rem;
  background: color-mix(in srgb, var(--muted) 15%, transparent);
}
.bucket-step.is-running .step-state {
  background: var(--accent-soft);
  color: var(--accent);
}
.bucket-step.is-completed .step-state {
  background: color-mix(in srgb, #16a34a 18%, transparent);
  color: #16a34a;
}
.step-feed-output {
  margin-top: 0.4rem;
  padding: 0.4rem 0.5rem;
  max-height: 11rem;
  overflow-y: auto;
  border-radius: 0.35rem;
  background: var(--layer, var(--surface));
  border: 1px solid var(--border-subtle);
  display: grid;
  gap: 0.25rem;
  font-size: 0.76rem;
  line-height: 1.45;
}
.feed-line {
  display: flex;
  gap: 0.4rem;
  align-items: baseline;
}
.feed-ts {
  flex-shrink: 0;
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.72rem;
}
.feed-text {
  white-space: pre-wrap;
  word-break: break-word;
}
.step-feed-empty {
  margin: 0.3rem 0 0;
  color: var(--muted);
  font-size: 0.74rem;
}
.other-groups {
  padding-left: 1.15rem;
}
.other-groups li {
  margin: 0.4rem 0;
}
.error {
  display: block;
  color: var(--danger);
}
</style>
