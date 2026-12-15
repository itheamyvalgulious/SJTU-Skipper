<script setup lang="ts">
import { Send } from "@lucide/vue";
import { computed, ref, useId, watch } from "vue";
import { ApiError, requestJson } from "../api/client";
import type { AgentLogResponse, AgentMessageRequest, ExecutionMetrics } from "../api/schemas";
import { useViewUpdates } from "../core/viewUpdates";
import { appStore } from "../stores/app";
import AppButton from "./AppButton.vue";
import AppFormField from "./AppFormField.vue";
import AppSelect from "./AppSelect.vue";
import ExecutionLog from "./ExecutionLog.vue";

const props = defineProps<{
  sessionId: string;
  archiveUrl?: string | undefined;
  agentId?: string;
  allowSessionSwitch?: boolean;
  inline?: boolean;
}>();
const emit = defineEmits<{ unavailable: []; select: [sessionId: string, agentId: string] }>();
const messageId = useId();
const log = ref<AgentLogResponse>();
const message = ref("");
const error = ref("");
const sendError = ref("");
const busy = ref(false);
const sessionOptions = computed(() => {
  const labels = new Set<string>();
  const duplicates = new Set<string>();
  const options = appStore.state.agentLogSessions.map((session) => {
    const label = `${session.class_id} / ${session.phase} / ${session.step_id}`;
    if (labels.has(label)) duplicates.add(label);
    labels.add(label);
    return { value: session.session_id, label };
  });
  for (const option of options) {
    if (duplicates.has(option.label)) option.label += `（${option.value}）`;
  }
  return options;
});
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const tokenFormat = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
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
const agents = computed(() => Object.values(log.value?.agents ?? {}));
const selectedAgentId = ref("");
const selectedAgent = computed(() =>
  agents.value.find((agent) => agent.id === selectedAgentId.value),
);
function selectAgent(id: string) {
  if (props.allowSessionSwitch) emit("select", props.sessionId, id);
  else selectedAgentId.value = id;
}
const agentOptions = computed(() =>
  agents.value.map((agent) => ({
    value: agent.id,
    label: `${agent.name}（${agent.role}）`,
  })),
);
watch(selectedAgentId, () => {
  ++submission;
  message.value = "";
  busy.value = false;
  sendError.value = "";
});
function onMessageKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return;
  event.preventDefault();
  void sendMessage();
}
let request = 0;
let submission = 0;
function clearSession() {
  ++request;
  ++submission;
  log.value = undefined;
  message.value = "";
  busy.value = false;
  error.value = "";
  sendError.value = "";
}
async function refresh() {
  if (!appStore.can("agent.log.read")) return;
  const id = props.sessionId;
  const sequence = ++request;
  try {
    const result = await requestJson<AgentLogResponse>(
      "GET",
      props.archiveUrl ?? `/api/agent/logs/${encodeURIComponent(id)}`,
    );
    if (sequence !== request || id !== props.sessionId) return;
    log.value = result;
    error.value = "";
  } catch (cause) {
    if (sequence !== request || id !== props.sessionId) return;
    if (cause instanceof ApiError && [403, 404].includes(cause.status)) {
      clearSession();
      if (!props.archiveUrl && cause.status === 404) emit("unavailable");
    } else error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function sendMessage() {
  if (props.archiveUrl || !appStore.can("agent.log.read") || !appStore.can("agent.message.send"))
    return;
  const recipient = selectedAgent.value;
  if (!recipient?.can_message || !message.value.trim() || busy.value) return;
  const id = props.sessionId;
  const sequence = ++submission;
  const draft = message.value;
  busy.value = true;
  sendError.value = "";
  try {
    const result = await requestJson<{ accepted: boolean; reason?: string }>(
      "POST",
      `/api/agent/logs/${encodeURIComponent(id)}/message`,
      { agent_id: recipient.id, message: draft.trim() } satisfies AgentMessageRequest,
    );
    if (sequence !== submission || id !== props.sessionId) return;
    if (!result.accepted) throw new Error(result.reason || "消息未送达．");
    if (message.value === draft) message.value = "";
    schedule();
  } catch (cause) {
    if (sequence !== submission || id !== props.sessionId) return;
    if (cause instanceof ApiError && [403, 404].includes(cause.status)) {
      clearSession();
      if (!props.archiveUrl && cause.status === 404) emit("unavailable");
    } else sendError.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (sequence === submission && id === props.sessionId) busy.value = false;
  }
}
const { schedule, active } = useViewUpdates(
  refresh,
  (event) =>
    !props.archiveUrl &&
    event.type === "agent.log.updated" &&
    event.payload.session_id === props.sessionId,
);
watch(
  [() => props.sessionId, () => props.archiveUrl],
  ([id], [oldId]) => {
    clearSession();
    if (id !== oldId) selectedAgentId.value = props.agentId ?? id;
    if (active.value) void refresh();
  },
  { immediate: true },
);
watch(
  () => props.agentId,
  (id) => {
    selectedAgentId.value = id ?? props.sessionId;
  },
);
watch(
  () => appStore.state.agentLogSessions.some((item) => item.session_id === props.sessionId),
  (present) => {
    if (!present && !props.archiveUrl) clearSession();
  },
);
</script>
<template>
  <section
    v-if="appStore.can('agent.log.read')"
    class="agent-log"
    :class="{ inline: props.inline }"
  >
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="sendError" role="alert" class="error">{{ sendError }}</p>
    <header class="agent-toolbar">
      <AppSelect
        v-if="allowSessionSwitch"
        data-log-session-select
        :model-value="sessionId"
        :options="sessionOptions"
        :disabled="!sessionOptions.length"
        aria-label="选择会话"
        placeholder="选择会话"
        @update:model-value="emit('select', $event, $event)"
      />
      <AppSelect
        data-log-member-select
        :model-value="selectedAgentId"
        :options="agentOptions"
        :disabled="!agentOptions.length"
        aria-label="选择 Agent"
        placeholder="选择 Agent"
        @update:model-value="selectAgent"
      />
      <dl v-if="selectedAgent && Object.keys(selectedAgent.metrics).length" class="metrics">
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
    <ExecutionLog
      v-if="selectedAgent"
      :key="selectedAgent.id"
      :agent-id="selectedAgent.id"
      :blocks="selectedAgent.blocks"
      :inline="props.inline"
      empty-text="等待 Agent 输出．"
    />
    <p v-else class="empty-state">暂无所选 Agent 的日志．</p>
    <form
      v-if="!archiveUrl && appStore.can('agent.message.send') && selectedAgent?.can_message"
      class="execution-composer"
      @submit.prevent="sendMessage"
    >
      <AppFormField :id="messageId" :label="`发送给 ${selectedAgent.name}`">
        <textarea
          :id="messageId"
          v-model="message"
          required
          placeholder="输入消息给 Agent"
          @keydown.shift.enter="onMessageKeydown"
        /></AppFormField
      >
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
.error {
  color: var(--error);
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
.execution-composer .app-form-field {
  margin: 0;
  max-width: none;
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
}
</style>
