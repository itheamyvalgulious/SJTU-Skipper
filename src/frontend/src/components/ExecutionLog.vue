<script setup lang="ts">
import {
  Activity,
  Bot,
  Brain,
  ChevronRight,
  MessageSquare,
  ShieldCheck,
  Terminal,
} from "@lucide/vue";
import { nextTick, ref, watch } from "vue";
import type { ExecutionBlock } from "../api/schemas";
import MarkdownView from "./MarkdownView.vue";

const props = defineProps<{
  blocks: ExecutionBlock[];
  inline?: boolean;
  agentId?: string;
  emptyText: string;
}>();
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const statusLabels: Record<string, string> = {
  pending: "等待中",
  streaming: "输出中",
  running: "进行中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};
function statusLabel(status?: string) {
  return status ? statusLabels[status] || status : "";
}
function blockText(block: ExecutionBlock) {
  return block.text || block.content || "";
}
function blockLabel(block: ExecutionBlock) {
  if (block.label) return block.label;
  if (block.kind === "tool" || block.kind === "tool_call")
    return block.tool_name || block.name || "工具调用";
  return (
    (
      {
        user: "你的消息",
        thinking: "思考",
        review: "审阅",
        text: "Agent 输出",
        prompt: "提示词",
        system: "系统提示词",
      } as Record<string, string>
    )[block.kind] || block.kind
  );
}
function blockIcon(block: ExecutionBlock) {
  if (block.kind === "activity") return Activity;
  if (block.kind === "thinking") return Brain;
  if (block.kind === "tool" || block.kind === "tool_call") return Terminal;
  if (block.kind === "review") return ShieldCheck;
  return block.kind === "user" ? MessageSquare : Bot;
}
function preview(block: ExecutionBlock) {
  if (block.status === "streaming" || block.status === "running") {
    const text = blockText(block).trimEnd();
    return text.slice(text.lastIndexOf("\n") + 1);
  }
  const text = blockText(block).trim();
  const end = text.indexOf("\n");
  return end < 0 ? text : text.slice(0, end);
}
const entries = ref<HTMLElement>();
let followOutput = true;
function trackScroll(): void {
  const element = entries.value;
  if (element) followOutput = element.scrollHeight - element.clientHeight - element.scrollTop <= 2;
}
watch(
  () => props.blocks,
  async () => {
    await nextTick();
    if (followOutput && entries.value) entries.value.scrollTop = entries.value.scrollHeight;
  },
  { immediate: true },
);
</script>

<template>
  <section
    ref="entries"
    class="entries"
    :class="{ inline }"
    :aria-label="agentId ? 'Agent 活动' : '执行日志'"
    aria-live="polite"
    aria-relevant="additions text"
    @scroll="trackScroll"
  >
    <div class="execution-log" :class="{ 'agent-section': agentId }" :data-agent-id="agentId">
      <details
        v-for="(block, index) in blocks"
        :key="block.id ?? index"
        class="execution-block"
        :class="`block-${block.kind}`"
        :data-block-id="block.id"
        :data-scene-id="block.scene_id"
        :data-status="block.status"
      >
        <summary>
          <ChevronRight class="disclosure-icon" :size="14" aria-hidden="true" />
          <component :is="blockIcon(block)" :size="16" aria-hidden="true" />
          <span class="block-label">{{ blockLabel(block) }}</span>
          <span v-if="preview(block)" class="execution-preview"
            ><span>{{ preview(block) }}</span></span
          >
          <span
            v-if="block.status && block.status !== 'completed'"
            class="status"
            :data-status="block.status"
            >{{
              statusLabel(block.status)
            }}</span
          >
          <span v-if="block.seconds != null" class="block-seconds"
            >{{ numberFormat.format(block.seconds) }} s</span
          >
        </summary>
        <div class="execution-body">
          <p v-if="block.error" class="error">{{ block.error }}</p>
          <pre v-if="block.plain && blockText(block)">{{ blockText(block) }}</pre>
          <template v-else-if="block.kind === 'tool' || block.kind === 'tool_call'">
            <template v-if="block.arguments != null"
              ><h3>参数</h3>
              <pre
              >{{ typeof block.arguments === "string" ? block.arguments : JSON.stringify(block.arguments, null, 2) }}</pre></template
            >
            <template v-if="block.result != null"
              ><h3>结果</h3>
              <pre
              >{{ typeof block.result === "string" ? block.result : JSON.stringify(block.result, null, 2) }}</pre></template
            >
            <MarkdownView v-if="blockText(block)" :source="blockText(block)" />
          </template>
          <template v-else-if="block.kind === 'review'">
            <pre v-if="block.report">{{ JSON.stringify(block.report, null, 2) }}</pre>
            <MarkdownView v-if="blockText(block)" :source="blockText(block)" />
          </template>
          <pre
            v-else-if="block.kind === 'thinking'"
            class="thinking-text"
          >{{ blockText(block) }}</pre>
          <MarkdownView v-else-if="!block.plain" :source="blockText(block)" />
        </div>
      </details>
      <p v-if="!blocks.length" class="empty-state">{{ emptyText }}</p>
    </div>
  </section>
</template>

<style scoped>
.entries {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}
.entries.inline {
  flex: none;
  height: clamp(24rem, 60vh, 48rem);
}
.execution-log {
  padding: 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--layer);
}
.execution-block {
  min-width: 0;
  border-bottom: 1px solid var(--border-subtle);
  border-radius: 10px;
}
.execution-block:last-child {
  border-bottom: 0;
}
.execution-block:hover {
  background: color-mix(in srgb, var(--surface) 60%, transparent);
}
summary {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.65rem 0.5rem;
  cursor: pointer;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary > svg {
  flex-shrink: 0;
  color: var(--muted);
}
.disclosure-icon {
  transition: transform 0.15s;
}
.execution-block[open] .disclosure-icon {
  transform: rotate(90deg);
}
.block-label {
  overflow-wrap: anywhere;
  font-size: 0.8rem;
  font-weight: 500;
}
.execution-preview {
  flex: 1;
  min-width: 0;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
  color: var(--muted);
  font-size: 0.8rem;
}
.execution-block:is([data-status="streaming"], [data-status="running"]) .execution-preview {
  display: flex;
  justify-content: flex-end;
}
.execution-block:is([data-status="streaming"], [data-status="running"]) .execution-preview > span {
  flex-shrink: 0;
  min-width: 100%;
}
.execution-block[open] .execution-preview {
  visibility: hidden;
}
.status {
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--muted);
  background: var(--layer-2);
  font-size: 0.75rem;
  white-space: nowrap;
}
.status[data-status="running"],
.status[data-status="streaming"] {
  color: var(--accent);
  background: var(--accent-soft);
}
.status[data-status="failed"],
.error {
  color: var(--error);
}
.status[data-status="completed"] {
  color: var(--success);
}
.block-seconds {
  margin-left: auto;
  color: var(--muted);
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.execution-body {
  padding: 0.5rem 1rem 1rem;
  overflow-wrap: anywhere;
}
.execution-body h3 {
  font-size: 0.8rem;
  color: var(--muted);
  margin: 0.5rem 0;
}
pre {
  margin: 0.5rem 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 0.8rem;
}
.block-user {
  border-left: 3px solid var(--accent);
}
.empty-state {
  margin: 0.75rem;
  color: var(--muted);
}
@media (max-width: 640px) {
  summary {
    flex-wrap: wrap;
  }
  .execution-preview {
    flex-basis: 40%;
  }
}
</style>
