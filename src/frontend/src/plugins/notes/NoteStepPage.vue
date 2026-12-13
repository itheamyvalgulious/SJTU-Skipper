<script setup lang="ts">
import { Maximize2, Minimize2, RefreshCw } from "@lucide/vue";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { NoteStepOutputResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import MarkdownView from "../../components/MarkdownView.vue";
import { useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const STEP_DEFS = [
  { id: "source", label: "1. 原始记录" },
  { id: "outline", label: "2. 四分类大纲" },
  { id: "draft", label: "3. 忠实初稿" },
  { id: "assess", label: "4. 补充评估" },
  { id: "supplement", label: "5. 补充写作" },
  { id: "review", label: "6. 全文审阅" },
  { id: "edit", label: "7. 定点修订" },
] as const;

const STATE_LABELS: Record<string, string> = {
  pending: "待执行",
  running: "进行中",
  completed: "已完成",
  skipped: "已跳过",
  failed: "失败",
};

const props = defineProps<{ classId?: string; stepId?: string }>();
const activeClassId = computed(() => props.classId || appStore.state.selectedClassId);
const activeStepId = ref(props.stepId || "outline");
const output = ref<NoteStepOutputResponse | null>(null);
const loading = ref(false);
const error = ref("");
const isFullscreen = ref(false);

const notePhase = computed(() =>
  appStore.state.schedulerState.phases.find(
    (phase) => phase.class_id === activeClassId.value && phase.phase === "note",
  ),
);

const stepStateMap = computed(() => {
  const map: Record<string, string> = {};
  for (const node of notePhase.value?.meta?.pipeline ?? []) {
    map[node.id] = node.state;
  }
  return map;
});

function selectStep(stepId: string): void {
  activeStepId.value = stepId;
}

function toggleFullscreen(): void {
  isFullscreen.value = !isFullscreen.value;
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && isFullscreen.value) {
    isFullscreen.value = false;
  }
}

async function refresh(): Promise<void> {
  if (!activeClassId.value || !activeStepId.value) {
    output.value = null;
    return;
  }
  const reqClass = activeClassId.value;
  const reqStep = activeStepId.value;
  loading.value = true;
  error.value = "";
  try {
    const result = await requestJson<NoteStepOutputResponse>(
      "GET",
      `/api/notes/${encodeURIComponent(reqClass)}/steps/${encodeURIComponent(reqStep)}`,
    );
    if (reqClass === activeClassId.value && reqStep === activeStepId.value) {
      output.value = result;
    }
  } catch (cause) {
    if (reqClass === activeClassId.value && reqStep === activeStepId.value) {
      error.value = cause instanceof Error ? cause.message : String(cause);
    }
  } finally {
    loading.value = false;
  }
}

const { schedule } = useViewUpdates(
  refresh,
  (event) =>
    (event.type === "scheduler.updated" || event.type === "reader.updated") &&
    (!event.payload.class_id || event.payload.class_id === activeClassId.value),
);

watch(
  () => props.stepId,
  (next) => {
    if (next) activeStepId.value = next;
  },
);
watch([activeClassId, activeStepId], schedule, { immediate: true });
onMounted(() => window.addEventListener("keydown", onKeydown));
onUnmounted(() => window.removeEventListener("keydown", onKeydown));
</script>

<template>
  <main class="note-step-page" :class="{ 'is-fullscreen': isFullscreen }">
    <header class="step-header">
      <div class="step-tabs" role="tablist" aria-label="7 步笔记产出切换">
        <button
          v-for="step in STEP_DEFS"
          :key="step.id"
          type="button"
          role="tab"
          class="step-tab"
          :class="{
            active: activeStepId === step.id,
            [`state-${stepStateMap[step.id] ?? 'pending'}`]: true,
          }"
          :aria-selected="activeStepId === step.id"
          :data-testid="`step-switcher-${step.id}`"
          @click="selectStep(step.id)"
        >
          {{ step.label }}
        </button>
      </div>
      <div class="header-actions">
        <AppButton
          type="button"
          variant="text"
          size="sm"
          :icon="RefreshCw"
          :busy="loading"
          aria-label="刷新步骤产出"
          title="刷新步骤产出"
          @click="refresh"
        >
          刷新
        </AppButton>
        <AppButton
          type="button"
          variant="text"
          size="sm"
          :icon="isFullscreen ? Minimize2 : Maximize2"
          :aria-label="isFullscreen ? '退出全屏' : '全屏查看'"
          :title="isFullscreen ? '退出全屏 (Esc)' : '全屏查看'"
          @click="toggleFullscreen"
        >
          {{ isFullscreen ? "退出全屏" : "全屏" }}
        </AppButton>
      </div>
    </header>

    <div v-if="output" class="step-meta-bar">
      <strong>{{ output.label }}</strong>
      <span class="badge" :class="`is-${output.state}`">
        {{ STATE_LABELS[output.state] ?? output.state }}
      </span>
      <span v-if="output.is_draft" class="badge is-draft">草稿/进行中预览</span>
      <span v-if="output.summary" class="summary-text">{{ output.summary }}</span>
      <span v-if="output.files.length" class="files-text">
        文件：{{ output.files.join("、") }}
      </span>
    </div>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="loading && !output" class="muted">正在加载步骤产出…</p>
    <p v-else-if="!activeClassId" class="muted">请先选择课次．</p>
    <p v-else-if="output && !output.available" class="muted">
      该步骤暂未生成产出（当前状态：{{ STATE_LABELS[output.state] ?? output.state }}）．生成开始或完成后会自动刷新．
    </p>
    <section v-else-if="output" class="step-markdown" data-testid="note-step-markdown">
      <MarkdownView :source="output.markdown" />
    </section>
  </main>
</template>

<style scoped>
.note-step-page {
  max-width: 58rem;
  margin-inline: auto;
  padding: 1rem;
  color: var(--fg);
}
.step-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--border-subtle);
  padding-bottom: 6px;
}
.step-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.step-tab {
  position: relative;
  padding: 6px 10px;
  border: 0;
  border-radius: 10px 10px 0 0;
  background: transparent;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.step-tab:hover {
  background: var(--hover);
  color: var(--fg);
}
.step-tab.active {
  background: var(--surface);
  color: var(--accent);
  font-weight: 600;
}
.step-tab.active::after {
  position: absolute;
  content: "";
  inset: auto 8px 0;
  height: 2px;
  border-radius: 999px;
  background: var(--accent);
}
.header-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}
.step-meta-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--layer, var(--surface));
  font-size: 13px;
}
.badge {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  background: color-mix(in srgb, var(--muted) 16%, transparent);
}
.badge.is-running {
  background: var(--accent-soft);
  color: var(--accent);
}
.badge.is-completed {
  background: color-mix(in srgb, #16a34a 18%, transparent);
  color: #16a34a;
}
.badge.is-draft {
  background: color-mix(in srgb, #d97706 18%, transparent);
  color: #d97706;
}
.summary-text,
.files-text,
.muted {
  color: var(--muted);
  font-size: 12px;
}
.error {
  color: var(--error);
}
.step-markdown {
  margin-top: 8px;
}
.note-step-page.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 1000;
  max-width: none;
  width: 100vw;
  height: 100dvh;
  overflow: auto;
  background: var(--surface);
  padding: 1.25rem clamp(1.25rem, 6vw, 5rem);
}
.note-step-page.is-fullscreen > .step-header,
.note-step-page.is-fullscreen > .step-meta-bar,
.note-step-page.is-fullscreen > .step-markdown {
  max-width: 72rem;
  margin-inline: auto;
}
</style>
