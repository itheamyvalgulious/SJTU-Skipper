<script setup lang="ts">
import { ChevronDown, ChevronUp, Trash2 } from "@lucide/vue";
import { computed, ref } from "vue";
import { requestJson } from "../api/client";
import { appStore } from "../stores/app";
import AgentLog from "./AgentLog.vue";
import AppButton from "./AppButton.vue";
import MarkdownView from "./MarkdownView.vue";

type Qa = import("../api/schemas").QaItem;
const props = defineProps<{
  items: Qa[];
  path: string;
  classId: string;
  parentId?: string | null;
  depth?: number;
  itemId?: string;
}>();
const emit = defineEmits<{ refresh: [] }>();
const children = computed(() =>
  props.items.filter(
    (item) =>
      (item.parent_qa_id ?? null) === (props.parentId ?? null) &&
      (!props.itemId || item.id === props.itemId),
  ),
);
function askSession(id: string) {
  return appStore.can("agent.log.read")
    ? appStore.logSession(props.classId, "ask", `ask_${id}`)
    : undefined;
}

const busy = ref<string | null>(null);
const statusLabels: Record<string, string> = {
  pending: "正在回答",
  done: "已回答",
  error: "回答失败",
};
const error = ref("");

async function action(id: string, type: "collapse" | "delete", collapsed?: boolean): Promise<void> {
  if (!appStore.can("ask.question.read")) return;
  if (!appStore.can(type === "collapse" ? "ask.question.collapse" : "ask.question.delete")) return;
  if (busy.value !== null) return;
  error.value = "";
  busy.value = id;
  try {
    const url = `/api/ask/${encodeURIComponent(props.classId)}/${encodeURIComponent(id)}`;
    await requestJson(
      type === "delete" ? "DELETE" : "POST",
      type === "delete" ? url : `${url}/collapse`,
      type === "delete" ? undefined : { collapsed },
    );
    emit("refresh");
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = null;
  }
}
</script>

<template>
  <div
    v-if="appStore.can('ask.question.read')"
    class="qa-list"
    :style="{ '--qa-depth': depth ?? 0 }"
  >
    <p v-if="error" role="alert">{{ error }}</p>
    <article v-for="item in children" :key="item.id" class="qa-card" :data-qa-id="item.id">
      <header>
        <strong>{{ item.intensity === "research" ? "深度提问" : "快速提问" }}</strong
        ><span>{{ statusLabels[item.status ?? ""] ?? item.status }}</span>
        <AppButton
          v-if="appStore.can('ask.question.collapse')"
          variant="text"
          type="button"
          :disabled="busy !== null"
          :icon="item.collapsed ? ChevronDown : ChevronUp"
          icon-only
          :aria-label="item.collapsed ? '展开回答' : '收起回答'"
          :title="item.collapsed ? '展开回答' : '收起回答'"
          @click.stop="action(item.id, 'collapse', !item.collapsed)"
        > </AppButton>
        <AppButton
          v-if="appStore.can('ask.question.delete')"
          variant="text"
          type="button"
          :disabled="busy !== null"
          :icon="Trash2"
          @click.stop="action(item.id, 'delete')"
        >
          删除
        </AppButton>
      </header>
      <blockquote v-if="item.anchor_quote">{{ item.anchor_quote }}</blockquote>
      <p class="question">{{ item.question }}</p>
      <MarkdownView
        v-if="!item.collapsed && item.answer"
        :source="item.answer"
        :anchors="items.filter((child) => child.parent_qa_id === item.id)"
        :heading-prefix="`qa-${item.id}`"
      >
        <template #anchor="{ id }">
          <QaThread
            :items="items"
            :path="path"
            :class-id="classId"
            :parent-id="item.id"
            :item-id="id"
            :depth="(depth ?? 0) + 1"
            @refresh="emit('refresh')"
          />
        </template>
      </MarkdownView>
      <template v-else-if="!item.collapsed && item.status === 'pending'">
        <template v-for="session in [askSession(item.id)]" :key="session?.session_id">
          <AgentLog
            v-if="appStore.can('agent.log.read') && session"
            :key="session.session_id"
            :session-id="session.session_id"
            inline
          />
        </template>
      </template>
      <p v-if="appStore.can('agent.log.read') && !item.collapsed && item.activity" class="activity">
        {{ String(item.activity.message ?? "") }}
      </p>
      <QaThread
        v-if="!item.collapsed && !item.answer"
        :items="items"
        :path="path"
        :class-id="classId"
        :parent-id="item.id"
        :depth="(depth ?? 0) + 1"
        @refresh="emit('refresh')"
      />
    </article>
  </div>
</template>

<style scoped>
.qa-list {
  margin: 0.8rem 0 0.8rem calc(min(var(--qa-depth), 4) * 1rem);
}
.qa-card {
  border: 1px solid var(--border, #d1d5db);
  border-radius: 0.55rem;
  padding: 0.8rem;
  margin: 0.65rem 0;
  background: var(--surface, white);
}
header {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
header span {
  opacity: 0.7;
  margin-right: auto;
}
button {
  cursor: pointer;
}
blockquote {
  border-left: 3px solid var(--accent, #6366f1);
  margin: 0.7rem 0;
  padding-left: 0.8rem;
  opacity: 0.8;
}
.question {
  font-weight: 600;
}
.activity {
  opacity: 0.75;
}
[role="alert"] {
  color: var(--error);
}
</style>
