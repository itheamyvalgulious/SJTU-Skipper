<script setup lang="ts">
import { ArrowDown, ArrowUp, X } from "@lucide/vue";
import AppButton from "../../components/AppButton.vue";
import AppProgress from "../../components/AppProgress.vue";
import AgentLogButton from "../../components/AgentLogButton.vue";
import NotePipelineStepper from "../../components/NotePipelineStepper.vue";
import { computed, ref } from "vue";
import type {
  PhaseDetail,
  PhaseKey,
  ReorderPhasesRequest,
  SchedulerState,
} from "../../api/schemas";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";
import { useViewUpdates } from "../../core/viewUpdates";

const state = computed(() => appStore.state.schedulerState);
const error = ref("");
const busy = ref(false);
const stateLabels: Record<string, string> = {
  pending: "未开始",
  running: "进行中",
  completed: "已完成",
};

function scopeKind(item: { scope?: { kind: string }; course_id?: string | null }): "class" | "course" {
  if (item.scope?.kind === "course" || item.course_id) return "course";
  return "class";
}

function scopeId(item: {
  scope?: { id: string };
  class_id?: string | null;
  course_id?: string | null;
}): string {
  return item.scope?.id || item.class_id || item.course_id || "";
}

function matchesKey(phase: PhaseDetail, key: PhaseKey): boolean {
  return (
    scopeKind(phase) === scopeKind(key) &&
    scopeId(phase) === scopeId(key) &&
    phase.phase === key.phase
  );
}

const phases = computed(() =>
  state.value.phase_order
    .map((key) => state.value.phases.find((phase) => matchesKey(phase, key)))
    .filter((phase): phase is PhaseDetail => phase !== undefined)
    .concat(state.value.phases.filter((phase) => phase.state === "completed")),
);

async function reorder(index: number, offset: number) {
  const next = [...state.value.phase_order];
  const target = index + offset;
  if (target < 0 || target >= next.length || busy.value) return;
  [next[index], next[target]] = [next[target] as PhaseKey, next[index] as PhaseKey];
  await mutate("POST", "/api/scheduler/phases/reorder", { order: next });
}

async function cancel(phase: PhaseDetail) {
  const kind = scopeKind(phase);
  const id = scopeId(phase);
  const query = kind === "course" ? "?scope_kind=course" : "";
  await mutate(
    "POST",
    `/api/scheduler/phases/${encodeURIComponent(id)}/${encodeURIComponent(phase.phase)}/cancel${query}`,
  );
}

async function mutate(method: string, path: string, body?: ReorderPhasesRequest) {
  busy.value = true;
  try {
    await requestJson(method, path, body);
    appStore.state.schedulerState = await requestJson<SchedulerState>(
      "GET",
      "/api/scheduler/state",
    );
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

useViewUpdates(
  async () => {
    try {
      appStore.state.schedulerState = await requestJson<SchedulerState>(
        "GET",
        "/api/scheduler/state",
      );
      error.value = "";
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : String(cause);
    }
  },
  () => false,
);
</script>

<template>
  <main class="queue-page">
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
      <article
        v-for="(phase, index) in phases"
        :key="`${scopeKind(phase)}:${scopeId(phase)}/${phase.phase}`"
        class="phase"
      >
        <header>
          <div>
            <strong>{{ phase.meta.title || phase.phase }}</strong
            ><small
              >{{ scopeKind(phase) === "course" ? "课程" : "课次" }}：{{ scopeId(phase) }}，状态：{{
                phase.meta.cancelled ? "已取消" : stateLabels[phase.state] || phase.state
              }}</small
            >
          </div>
          <div class="actions">
            <AppButton
              type="button"
              :disabled="busy || phase.state === 'completed' || index === 0"
              variant="secondary"
              :icon="ArrowUp"
              icon-only
              aria-label="上移阶段"
              title="上移阶段"
              @click="reorder(index, -1)"
            > </AppButton><AppButton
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
            > </AppButton><AppButton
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
        <NotePipelineStepper v-if="phase.meta.pipeline?.length" :nodes="phase.meta.pipeline" compact />
        <ul>
          <li v-for="group in phase.groups" :key="group.id">
            <span>{{ group.id }}（{{ stateLabels[group.state] || group.state }}）</span>
            <ul>
              <li v-for="step in group.steps" :key="step.id">
                <AgentLogButton
                  :class-id="scopeId(phase)"
                  :phase="phase.phase"
                  :step-id="step.id"
                  v-if="
                    step.state === 'running' &&
                    (step.meta.agent === true ||
                      step.meta.type === 'agent' ||
                      (phase.phase === 'note' &&
                        ['write', 'outline', 'draft', 'review', 'edit'].includes(step.id)) ||
                      (phase.phase === 'semester' && step.id === 'write') ||
                      step.id === 'live_notes' ||
                      step.id.startsWith('note_') ||
                      step.id.startsWith('supplement_') ||
                      step.id.startsWith('assess_') ||
                      step.id.startsWith('chunk_note_') ||
                      step.id.startsWith('ask_'))
                  "
                >
                  {{ step.meta.title || step.id }}（{{ stateLabels[step.state] || step.state }}）
                </AgentLogButton><span v-else
                  >{{ step.meta.title || step.id }}（{{
                    step.meta.skipped ? "已跳过" : stateLabels[step.state] || step.state
                  }}）</span
                ><span v-if="step.error" class="error">{{ step.error }}</span>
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
.phase ul {
  padding-left: 1.15rem;
}
.phase li {
  margin: 0.4rem 0;
}
.error {
  display: block;
  color: var(--danger);
}
</style>
