<script setup lang="ts">
import { Bot, Brain, ChevronRight, MessageSquare, Send, ShieldCheck, Terminal } from "@lucide/vue";
import AppButton from "./AppButton.vue";
import { computed, nextTick, ref, useId, watch } from "vue";
import { ApiError, requestJson } from "../api/client";
import type { AgentLogResponse, ExecutionBlock, ExecutionMetrics } from "../api/schemas";
import { useViewUpdates } from "../core/viewUpdates";
import MarkdownView from "./MarkdownView.vue";
import AppSelect from "./AppSelect.vue";

const props = defineProps<{ classId: string; phase: string; stepId: string; inline?: boolean }>();
const messageId = useId();
const classId = computed(() => props.classId);
const phase = computed(() => props.phase);
const stepId = computed(() => props.stepId);
const log = ref<AgentLogResponse>({
  step_id: "",
  state: "pending",
  agent_session_id: null,
  can_message: false,
  agents: {},
});
const message = ref("");
const error = ref("");
const busy = ref(false);
const canMessage = computed(() => log.value.can_message);
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const tokenFormat = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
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
function metricsFor(metrics: ExecutionMetrics) {
  const seconds = (value: number | null | undefined) =>
    value == null ? "未提供" : `${numberFormat.format(value)} s`;
  const tokens = (value: number | null | undefined) =>
    value == null ? "未提供" : tokenFormat.format(value);
  const context =
    metrics.context_tokens != null && metrics.context_window != null && metrics.context_window > 0
      ? `${numberFormat.format((100 * metrics.context_tokens) / metrics.context_window)}% / ${tokens(metrics.context_window)}`
      : tokens(metrics.context_tokens);
  return [
    { label: "模型", value: metrics.model ?? "未提供" },
    { label: "思考级别", value: metrics.thinking ?? "未提供" },
    { label: "上下文", value: context },
    { label: "LLM 用时", value: seconds(metrics.llm_seconds) },
    { label: "工具用时", value: seconds(metrics.tool_seconds) },
    {
      label: "生成速度",
      value:
        metrics.tokens_per_second == null
          ? "未提供"
          : `${numberFormat.format(metrics.tokens_per_second)} tok/s`,
    },
    ...(metrics.output_tokens == null
      ? []
      : [{ label: "输出 token", value: tokens(metrics.output_tokens) }]),
  ];
}
function blockText(block: ExecutionBlock) {
  return block.text || block.content || "";
}
function blockLabel(block: ExecutionBlock) {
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
const agents = computed(() => Object.values(log.value.agents));
const selectedAgentId = ref("");
watch(
  agents,
  (values) => {
    if (!selectedAgentId.value && values[0]) selectedAgentId.value = values[0].id;
  },
  { immediate: true, flush: "sync" },
);
const selectedAgent = computed(() => log.value.agents[selectedAgentId.value] ?? agents.value[0]);
const agentOptions = computed(() =>
  agents.value.map((agent) => ({
    value: agent.id,
    label: `${agent.name}（${agent.role}）`,
  })),
);
const visibleAgents = computed(() => (selectedAgent.value ? [selectedAgent.value] : []));
const entries = ref<HTMLElement>();
let followOutput = true;
function trackScroll(): void {
  const element = entries.value;
  if (element) followOutput = element.scrollHeight - element.clientHeight - element.scrollTop <= 2;
}
watch(log, async () => {
  await nextTick();
  if (followOutput && entries.value) entries.value.scrollTop = entries.value.scrollHeight;
});
watch(selectedAgentId, async () => {
  followOutput = true;
  await nextTick();
  if (entries.value) entries.value.scrollTop = entries.value.scrollHeight;
});
function onMessageKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return;
  event.preventDefault();
  void sendMessage();
}
async function refresh() {
  if (!classId.value || !phase.value || !stepId.value) return;
  try {
    log.value = await requestJson<AgentLogResponse>(
      "GET",
      `/api/agent/logs/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase.value)}/${encodeURIComponent(stepId.value)}`,
    );
    error.value = "";
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404) {
      log.value = {
        step_id: stepId.value,
        state: "completed",
        agent_session_id: null,
        can_message: false,
        agents: {},
      };
      selectedAgentId.value = "";
      error.value = "";
    } else error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function sendMessage() {
  if (!canMessage.value || !message.value.trim() || busy.value) return;
  busy.value = true;
  try {
    const result = await requestJson<{ accepted: boolean; reason?: string }>(
      "POST",
      `/api/agent/logs/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase.value)}/${encodeURIComponent(stepId.value)}/message`,
      { message: message.value.trim() },
    );
    if (!result.accepted) throw new Error(result.reason || "消息未送达．");
    message.value = "";
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
const { schedule } = useViewUpdates(
  refresh,
  (event) =>
    (event.type === "agent.log.updated" || event.type === "scheduler.updated") &&
    (!event.payload.class_id || event.payload.class_id === classId.value) &&
    (!event.payload.phase || event.payload.phase === phase.value) &&
    (!event.payload.step_id || event.payload.step_id === stepId.value),
);
watch([classId, phase, stepId], schedule, { immediate: true });
</script>
<template>
  <section class="agent-log" :class="{ inline: props.inline }">
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <header v-if="selectedAgent" class="agent-toolbar">
      <AppSelect
        :model-value="selectedAgent.id"
        :options="agentOptions"
        aria-label="选择 Agent"
        @update:model-value="selectedAgentId = $event"
      />
      <dl v-if="Object.keys(selectedAgent.metrics).length" class="metrics">
        <div
          v-for="metric in metricsFor(selectedAgent.metrics)"
          :key="metric.label"
          class="execution-metric"
        >
          <dt>{{ metric.label }}</dt>
          <dd>{{ metric.value }}</dd>
        </div>
      </dl>
    </header>
    <section
      ref="entries"
      @scroll="trackScroll"
      class="entries"
      aria-label="Agent 活动"
      aria-live="polite"
      aria-relevant="additions text"
    >
      <section
        v-for="agent in visibleAgents"
        :key="agent.id"
        class="agent-section"
        :data-agent-id="agent.id"
      >
        <div class="execution-log">
          <details
            v-for="(block, index) in agent.blocks"
            :key="block.id ?? index"
            class="execution-block"
            :class="`block-${block.kind}`"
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
              <template v-if="block.kind === 'tool' || block.kind === 'tool_call'">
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
                <p v-if="block.error" class="error">{{ block.error }}</p>
                <pre v-if="block.report">{{ JSON.stringify(block.report, null, 2) }}</pre>
                <MarkdownView v-if="blockText(block)" :source="blockText(block)" />
              </template>
              <pre
                v-else-if="block.kind === 'thinking'"
                class="thinking-text"
              >{{ blockText(block) }}</pre>
              <MarkdownView v-else :source="blockText(block)" />
            </div>
          </details>
          <p v-if="!agent.blocks.length" class="empty-state">等待 Agent 输出．</p>
        </div>
      </section>
      <p v-if="!agents.length" class="empty-state">暂无日志．任务开始后，执行记录会显示在这里．</p>
    </section>
    <form v-if="canMessage" class="execution-composer" @submit.prevent="sendMessage">
      <label :for="messageId">发送消息</label>
      <textarea
        :id="messageId"
        v-model="message"
        required
        placeholder="输入消息给 Agent"
        @keydown.shift.enter="onMessageKeydown"
      />
      <AppButton variant="secondary" :icon="Send" type="submit" :disabled="busy || !message.trim()"
        >发送</AppButton
      >
    </form>
  </section>
</template>
<style scoped>
.agent-log {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  min-height: 0;
  height: 100%;
  padding: 1.25rem;
  overflow: hidden;
}
.agent-log.inline {
  height: auto;
  padding: 0.75rem;
}
.agent-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem 0.75rem;
}
.entries {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}
.agent-log.inline .entries {
  flex: none;
  height: clamp(24rem, 60vh, 48rem);
}
.agent-toolbar {
  flex-shrink: 0;
}
.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin: 0 0 0 auto;
}
.execution-metric {
  display: flex;
  align-items: baseline;
  gap: 0.35rem;
  padding: 3px 10px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--layer);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.execution-metric dt {
  color: var(--muted);
}
.execution-metric dd {
  margin: 0;
  overflow-wrap: anywhere;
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
  flex-shrink: 0;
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
.execution-composer {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: end;
  gap: 0.5rem;
  padding: 10px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 20px;
  background: var(--layer);
}
.execution-composer label {
  grid-column: 1 / -1;
  font-size: 0.8rem;
  color: var(--muted);
}
textarea {
  min-height: 4rem;
  max-height: 30vh;
  width: 100%;
  resize: vertical;
}
@media (max-width: 640px) {
  .agent-log {
    padding: 0.75rem;
  }
  .metrics {
    width: 100%;
    margin-left: 0;
  }
  summary {
    flex-wrap: wrap;
  }
  .execution-preview {
    flex-basis: 40%;
  }
}
</style>
