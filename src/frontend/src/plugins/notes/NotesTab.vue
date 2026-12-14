<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { FilePenLine, Files, FileText, Logs, RefreshCw, Trash2 } from "@lucide/vue";
import { computed, ref, shallowRef, watch } from "vue";
import { requestJson } from "../../api/client";
import type {
  DocEntry,
  JsonPrimitive,
  NoteGenerateRequest,
  SettingDefinition,
  SettingsResponse,
} from "../../api/schemas";
import AgentLogButton from "../../components/AgentLogButton.vue";
import AppButton from "../../components/AppButton.vue";
import AppDropdown from "../../components/AppDropdown.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import AppSplitButton from "../../components/AppSplitButton.vue";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

import {
  fetchDocuments,
  groupDocuments,
  openDocument,
  preferredDocument,
} from "../reader/documents";

type Doc = DocEntry;
const classId = computed(() => appStore.state.selectedClassId);
const beginRead = useLatestRequest(classId);
const beginAction = useLatestRequest(classId);
const logSteps = computed(() =>
  !appStore.can("agent.log.read")
    ? []
    : appStore.state.agentLogSessions.filter(
        (session) =>
          session.class_id === classId.value &&
          ((session.phase === "note" && session.step_id === "write") ||
            (session.phase === "prepare" &&
              (session.step_id.startsWith("chunk_note_") || session.step_id === "live_notes"))) &&
          appStore.logSession(session.class_id, session.phase, session.step_id) === session,
      ),
);
const notePhase = computed(() =>
  !appStore.can("scheduler.state.read")
    ? undefined
    : appStore.state.schedulerState.phases.find(
        (phase) =>
          phase.scope.kind === "class" &&
          phase.scope.id === classId.value &&
          phase.phase === "note",
      ),
);
const docs = ref<Doc[]>([]);
const visualOnly = ref(false);
const documentGroups = computed(() =>
  groupDocuments(docs.value).map((group) => ({
    ...group,
    doc: group.documents[0],
    title: `打开${group.title}`,
  })),
);
const defaultDocument = computed(() => preferredDocument(documentGroups.value));
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const instruction = ref("");
const beginSettings = useLatestRequest(classId);
const scopeSettings = shallowRef<SettingDefinition[]>([]);
const scopes = ref<Record<string, JsonPrimitive>>({});
const savingScope = ref(false);
async function loadScopes(current: () => boolean): Promise<void> {
  if (!appStore.can("settings.personal.read") || !appStore.can("notes.generate")) return;
  const result = await requestJson<SettingsResponse>("GET", "/api/settings");
  if (!current()) return;
  scopeSettings.value = result.groups
    .flatMap((group) => group.items)
    .filter(
      (item) => item.key === "notes.generation_mode" || item.key === "notes.supplement_level",
    );
  for (const item of scopeSettings.value)
    scopes.value[item.key] = (result.values[item.key] ?? item.default) as JsonPrimitive;
}
async function setScope(key: string, value: string | number | boolean | null): Promise<void> {
  if (
    !appStore.can("settings.personal.read") ||
    !appStore.can("settings.personal.write") ||
    !appStore.can("notes.generate")
  )
    return;
  const previous = scopes.value[key];
  scopes.value[key] = value;
  savingScope.value = true;
  try {
    await requestJson("PUT", "/api/settings", { values: { [key]: value } });
  } catch (cause) {
    scopes.value[key] = previous ?? null;
    appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
  } finally {
    savingScope.value = false;
  }
}
async function refresh(): Promise<void> {
  const current = beginRead();
  if (!appStore.can("reader.document.read")) return;
  if (!classId.value) {
    docs.value = [];
    visualOnly.value = false;
    return;
  }
  loading.value = true;
  error.value = "";
  const requestedClassId = classId.value;
  try {
    const result = await fetchDocuments(requestedClassId);
    if (!current()) return;
    docs.value = result.documents;
    visualOnly.value = result.visualOnly;
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) loading.value = false;
  }
}
async function generate(): Promise<void> {
  if (!appStore.can("notes.generate")) return;
  if (busy.value || !classId.value) return;
  const current = beginAction();
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/notes/${encodeURIComponent(classId.value)}/generate`, {
      instruction: instruction.value.trim() || null,
    } satisfies NoteGenerateRequest);
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}
async function deleteNotes(): Promise<void> {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.output.clear")) return;
  if (busy.value || !classId.value) return;
  const current = beginAction();
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/note/output`,
    );
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}
const { invalidate } = useViewUpdates(
  async () => {
    const current = beginSettings();
    if (!scopeSettings.value.length) {
      try {
        await loadScopes(current);
      } catch (cause) {
        if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
      }
    }
    if (current()) await refresh();
  },
  (event) =>
    (event.type === "reader.updated" || event.type === "scheduler.updated") &&
    (!event.payload.class_id || event.payload.class_id === classId.value),
);
watch(
  classId,
  () => {
    docs.value = [];
    loading.value = false;
    busy.value = false;
    instruction.value = "";
    error.value = "";
    visualOnly.value = false;
    invalidate();
  },
  { immediate: true },
);
</script>

<template>
  <AppPanel class="notes-tab" title="笔记">
    <template #actions>
      <AppButton
        v-if="appStore.can('reader.document.read')"
        :icon="RefreshCw"
        variant="text"
        type="button"
        :disabled="loading"
        @click="refresh"
        icon-only
        aria-label="刷新笔记"
        title="刷新笔记"
      />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!classId">请先选择课次．</p>
    <template v-else>
      <p
        v-if="visualOnly || notePhase?.meta?.visual_only"
        class="visual-only-badge"
        data-testid="visual-only-badge"
      >
        仅画面（STT 额度不足/未启用）
      </p>
      <div
        v-if="
          appStore.can('settings.personal.read') &&
          appStore.can('notes.generate') &&
          scopeSettings.length
        "
        class="scope-settings"
      >
        <AppFormField
          v-for="item in scopeSettings"
          :key="item.key"
          :id="`notes-scope-${item.key}`"
          :label="item.label"
        >
          <AppSelect
            :id="`notes-scope-${item.key}`"
            :model-value="scopes[item.key] ?? null"
            @update:model-value="setScope(item.key, $event)"
            :disabled="!appStore.can('settings.personal.write') || savingScope"
            :options="item.options"
            :aria-label="item.label"
          />
        </AppFormField>
      </div>
      <div class="actions">
        <AppButton
          v-if="appStore.can('notes.generate')"
          :icon="FilePenLine"
          variant="primary"
          type="button"
          :disabled="busy || savingScope"
          @click="generate"
          >{{
            docs.some((doc) => doc.source_kind === "published") ? "重新生成笔记" : "生成笔记"
          }}</AppButton
        >
        <AppButton
          v-if="appStore.can('scheduler.state.read') && appStore.can('scheduler.output.clear')"
          :icon="Trash2"
          variant="danger"
          type="button"
          :disabled="busy || !docs.length"
          @click="deleteNotes"
        >
          删除笔记输出
        </AppButton>
      </div>
      <AppFormField id="notes-instruction" label="生成说明" v-if="appStore.can('notes.generate')"
        ><textarea
          id="notes-instruction"
          v-model="instruction"
          rows="3"
          placeholder="可选的生成要求"
        /></AppFormField
      >
      <AppDropdown
        v-if="appStore.can('agent.log.read')"
        data-notes-log-menu
        title="查看 Agent 日志"
        :icon="Logs"
        :disabled="!logSteps.length"
      >
        <AgentLogButton v-for="session in logSteps" :key="session.session_id" :session="session">
          {{
            session.phase === "note"
              ? `完整笔记（${session.step_id}）`
              : `分段笔记（${session.step_id}）`
          }}
        </AgentLogButton>
      </AppDropdown>
      <AppSplitButton
        v-if="appStore.can('reader.document.read')"
        menu-label="选择笔记"
        :title="documentGroups[0]?.title ?? '打开笔记'"
        :icon="
          documentGroups[0]?.chunk
            ? Files
            : defaultDocument?.source_kind === 'draft'
              ? FilePenLine
              : FileText
        "
        :disabled="!documentGroups.length"
        @click="defaultDocument && openDocument(classId, defaultDocument)"
      >
        <AppButton
          v-for="group in documentGroups"
          :key="group.doc.key"
          :icon="group.chunk ? Files : group.doc.source_kind === 'draft' ? FilePenLine : FileText"
          type="button"
          @click="openDocument(classId, group.doc)"
        >
          {{ group.title }}
        </AppButton>
      </AppSplitButton>
    </template>
  </AppPanel>
</template>

<style scoped>
.actions {
  display: grid;
  gap: 0.4rem;
  margin: 0.5rem 0;
}

textarea {
  width: 100%;
  resize: vertical;
  padding: 0.45rem;
}
.visual-only-badge {
  margin: 0.35rem 0 0.55rem;
  padding: 0.3rem 0.55rem;
  border-radius: 0.35rem;
  font-size: 0.8rem;
  font-weight: 500;
  background: color-mix(in srgb, var(--accent, #2563eb) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--accent, #2563eb) 35%, var(--border));
}
</style>
