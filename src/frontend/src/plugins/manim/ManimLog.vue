<script setup lang="ts">
import { ChevronRight } from "@lucide/vue";
import { computed, ref, shallowRef, watch } from "vue";
import { ApiError, requestJson } from "../../api/client";
import type { ExecutionBlock } from "../../api/schemas";
import AppSelect from "../../components/AppSelect.vue";
import ExecutionLog from "../../components/ExecutionLog.vue";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";

const props = defineProps<{ lectureId: string; runId: string; active: boolean }>();
type LogBlock = ExecutionBlock & { id: string; name: string };
interface Snapshot {
  run_id: string;
  cursor: number;
  blocks: LogBlock[];
}

const titles: Record<string, string> = {
  "course-understanding": "梳理大纲",
  "concise-director": "规划分镜",
  "content-review": "审阅内容",
  "format-repair": "修正格式",
  "manim-generation": "生成代码",
  "error-repair": "修复代码",
  "visual-review": "审阅画面",
  runtime: "检查运行环境",
  "code-check": "检查代码",
  preview: "渲染预览",
  final: "渲染成片",
  compose: "合成视频",
  acceptance: "验收视频",
  "content-revision": "修订内容",
};
const markdownStages = new Set([
  "course-understanding",
  "concise-director",
  "content-review",
  "visual-review",
]);
function displayBlock(block: LogBlock): ExecutionBlock {
  const title = titles[block.name] ?? block.name;
  return {
    ...block,
    label: block.scene_id ? `${block.scene_id} · ${title}` : title,
    plain: block.kind !== "text" || block.status !== "completed" || !markdownStages.has(block.name),
  };
}

let cursor = 0;
const byId = new Map<string, ExecutionBlock>();
const blocks = shallowRef<ExecutionBlock[]>([]);
const sceneId = ref("");
const error = ref("");
const sceneOptions = computed(() => {
  const seen = new Set<string>();
  const options = [{ value: "", label: "全部" }];
  for (const { scene_id } of blocks.value) {
    if (!scene_id || seen.has(scene_id)) continue;
    seen.add(scene_id);
    options.push({ value: scene_id, label: scene_id });
  }
  return options;
});
const filtered = computed(() =>
  sceneId.value ? blocks.value.filter((block) => block.scene_id === sceneId.value) : blocks.value,
);

function clearLog() {
  cursor = 0;
  byId.clear();
  blocks.value = [];
  sceneId.value = "";
}

const { active: visible, schedule } = useViewUpdates(
  refresh,
  (event) =>
    event.type === "manim.log.updated" &&
    `class:${event.payload.class_id}` === props.lectureId &&
    event.payload.run_id === props.runId,
);
const beginRequest = useLatestRequest(visible);
watch(
  () => props.active,
  (active) => {
    if (!active) schedule();
  },
);
async function refresh() {
  const current = beginRequest();
  try {
    const snapshot = await requestJson<Snapshot>(
      "GET",
      `/api/manim/${encodeURIComponent(props.lectureId)}/log?run_id=${encodeURIComponent(props.runId)}&after=${cursor}`,
    );
    if (!current() || snapshot.run_id !== props.runId) return;
    error.value = "";
    if (snapshot.cursor === 0) {
      clearLog();
      return;
    }
    cursor = snapshot.cursor;
    if (!snapshot.blocks.length) return;
    for (const block of snapshot.blocks) byId.set(block.id, displayBlock(block));
    blocks.value = Array.from(byId.values());
  } catch (cause) {
    if (!current()) return;
    if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
      clearLog();
      error.value = "";
    } else {
      error.value = cause instanceof Error ? cause.message : String(cause);
    }
  }
}
</script>

<template>
  <p v-if="error" role="alert" class="log-error">{{ error }}</p>
  <details v-if="active || blocks.length" class="manim-log" :data-run-id="runId" :open="active">
    <summary>
      <ChevronRight :size="16" aria-hidden="true" />
      生成日志
    </summary>
    <AppSelect
      v-if="sceneOptions.length > 1"
      v-model="sceneId"
      class="scene-select"
      aria-label="筛选镜头"
      :options="sceneOptions"
    />
    <ExecutionLog :key="sceneId" :blocks="filtered" inline empty-text="等待生成日志．" />
  </details>
</template>

<style scoped>
.manim-log {
  max-width: 72rem;
  margin: 0.75rem 0;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
}
summary {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.75rem;
  cursor: pointer;
  list-style: none;
  font-weight: 500;
}
summary::-webkit-details-marker {
  display: none;
}
summary > svg {
  color: var(--muted);
  transition: transform 0.15s;
}
.manim-log[open] > summary > svg {
  transform: rotate(90deg);
}
.scene-select {
  width: min(14rem, 100% - 1.5rem);
  margin: 0 0.75rem;
}
.entries {
  margin: 0.75rem;
}
.log-error {
  color: var(--error);
  overflow-wrap: anywhere;
}
</style>
