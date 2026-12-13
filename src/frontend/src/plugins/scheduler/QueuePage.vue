<script setup lang="ts">
import { ArrowDown, ArrowUp, X } from "@lucide/vue";
import AppButton from "../../components/AppButton.vue";
import AppProgress from "../../components/AppProgress.vue";
import AgentLogButton from "../../components/AgentLogButton.vue";
import { computed, ref } from "vue";
import type {
  PhaseDetail,
  PhaseKey,
  ReorderPhasesRequest,
  SchedulerState,
  StepDetail,
} from "../../api/schemas";
import { requestJson } from "../../api/client";
import { appStore, matchesPhase, phaseId, phaseKind } from "../../stores/app";
import { useViewUpdates } from "../../core/viewUpdates";

const state = computed(() => appStore.state.schedulerState);
const error = ref("");
const busy = ref(false);
const stateLabels: Record<string, string> = {
  pending: "未开始",
  running: "进行中",
  completed: "已完成",
};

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

async function reorder(index: number, offset: number) {
  const next = [...state.value.phase_order];
  const target = index + offset;
  if (target < 0 || target >= next.length || busy.value) return;
  [next[index], next[target]] = [next[target] as PhaseKey, next[index] as PhaseKey];
  await mutate("POST", "/api/scheduler/phases/reorder", {
    order: next.map(({ scope, phase }) => ({ scope, phase })),
  });
}

async function cancel(phase: PhaseDetail) {
  await mutate(
    "POST",
    `/api/scheduler/scopes/${phaseKind(phase)}/${encodeURIComponent(phaseId(phase))}/phases/${encodeURIComponent(phase.phase)}/cancel`,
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
        :key="`${phaseKind(phase)}:${phaseId(phase)}/${phase.phase}`"
        class="phase"
      >
        <header>
          <div>
            <strong>{{ phase.meta.title || phase.phase }}</strong
            ><small
              >{{ phaseKind(phase) === "course" ? "课程" : "课次" }}：{{ phaseId(phase) }}，状态：{{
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
        <ul>
          <li v-for="group in phase.groups" :key="group.id">
            <span>{{ group.id }}（{{ stateLabels[group.state] || group.state }}）</span>
            <ul>
              <li v-for="step in group.steps" :key="step.id">
                <template
                  v-for="session in [
                    appStore.logSession(phaseId(phase), phase.phase, step.id, phaseKind(phase)),
                  ]"
                  :key="session?.session_id"
                >
                  <AgentLogButton v-if="session" :session="session">
                    {{ stepLabel(step) }}
                  </AgentLogButton>
                  <span v-else>{{ stepLabel(step) }}</span>
                </template>
                <span v-if="step.error" class="error">{{ step.error }}</span>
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
