<script setup lang="ts">
import { Eye } from "@lucide/vue";
import type { PipelineNodeStatus } from "../api/schemas";

const props = withDefaults(
  defineProps<{
    nodes: PipelineNodeStatus[];
    compact?: boolean;
    clickable?: boolean;
  }>(),
  {
    clickable: true,
  },
);

const emit = defineEmits<{ selectStep: [node: PipelineNodeStatus] }>();

const stateLabels: Record<string, string> = {
  pending: "待执行",
  running: "进行中",
  completed: "已完成",
  skipped: "已跳过",
  failed: "失败",
};

function badgeText(node: PipelineNodeStatus): string {
  if (
    (node.id === "assess" || node.id === "supplement") &&
    typeof node.total === "number" &&
    node.total > 0
  ) {
    const done = typeof node.completed === "number" ? node.completed : 0;
    return `${done}/${node.total}`;
  }
  return stateLabels[node.state] ?? node.state;
}

function handleClick(node: PipelineNodeStatus): void {
  if (!props.clickable) return;
  emit("selectStep", node);
}
</script>

<template>
  <section
    class="pipeline-stepper"
    :class="{ compact }"
    aria-label="7 步笔记流水线状态"
    data-testid="note-pipeline-stepper"
  >
    <ol class="stepper-list">
      <li
        v-for="(node, idx) in nodes"
        :key="node.id"
        class="stepper-node"
        :class="`is-${node.state}`"
        :data-step-id="node.id"
        :data-step-state="node.state"
      >
        <button
          v-if="clickable"
          type="button"
          class="stepper-node-btn"
          :title="`查看「${node.label}」步骤产出`"
          :data-testid="`pipeline-step-${node.id}`"
          @click="handleClick(node)"
        >
          <div class="node-head">
            <span class="node-index">{{ idx + 1 }}</span>
            <strong class="node-label">{{ node.label }}</strong>
            <span class="node-badge">{{ badgeText(node) }}</span>
            <Eye class="node-view-icon" :size="13" aria-hidden="true" />
          </div>
          <small v-if="(node.summary || node.detail) && !compact" class="node-summary">{{
            node.summary || node.detail
          }}</small>
        </button>
        <template v-else>
          <div class="node-head">
            <span class="node-index">{{ idx + 1 }}</span>
            <strong class="node-label">{{ node.label }}</strong>
            <span class="node-badge">{{ badgeText(node) }}</span>
          </div>
          <small v-if="(node.summary || node.detail) && !compact" class="node-summary">{{
            node.summary || node.detail
          }}</small>
        </template>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.pipeline-stepper {
  margin: 0.55rem 0;
  padding: 0.55rem;
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  background: color-mix(in srgb, var(--surface, transparent) 70%, transparent);
}
.stepper-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.38rem;
}
.pipeline-stepper.compact .stepper-list {
  grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
}
.stepper-node {
  border-radius: 0.35rem;
  border: 1px solid var(--border);
  font-size: 0.8rem;
  overflow: hidden;
}
.stepper-node:not(:has(.stepper-node-btn)) {
  padding: 0.35rem 0.5rem;
}
.stepper-node-btn {
  display: block;
  width: 100%;
  padding: 0.35rem 0.5rem;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.stepper-node-btn:hover {
  background: var(--hover);
}
.node-head {
  display: flex;
  align-items: center;
  gap: 0.38rem;
}
.node-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.15rem;
  height: 1.15rem;
  border-radius: 999px;
  font-size: 0.7rem;
  font-weight: 600;
  background: color-mix(in srgb, var(--muted, #64748b) 20%, transparent);
}
.node-label {
  flex: 1;
  min-width: 0;
  font-weight: 600;
}
.node-badge {
  font-size: 0.72rem;
  padding: 0.1rem 0.38rem;
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted, #64748b) 16%, transparent);
}
.node-view-icon {
  flex-shrink: 0;
  color: var(--muted);
  opacity: 0.72;
}
.stepper-node-btn:hover .node-view-icon {
  color: var(--accent);
  opacity: 1;
}
.node-summary {
  display: block;
  margin-top: 0.2rem;
  color: var(--muted);
  font-size: 0.73rem;
}
.stepper-node.is-running {
  border-color: var(--accent, #2563eb);
  background: color-mix(in srgb, var(--accent, #2563eb) 10%, transparent);
}
.stepper-node.is-running .node-index,
.stepper-node.is-running .node-badge {
  background: color-mix(in srgb, var(--accent, #2563eb) 22%, transparent);
}
.stepper-node.is-completed {
  border-color: color-mix(in srgb, #16a34a 45%, var(--border));
}
.stepper-node.is-completed .node-badge {
  background: color-mix(in srgb, #16a34a 18%, transparent);
}
.stepper-node.is-skipped {
  opacity: 0.82;
  border-style: dashed;
}
.stepper-node.is-failed {
  border-color: var(--danger, #dc2626);
  background: color-mix(in srgb, var(--danger, #dc2626) 10%, transparent);
}
</style>
