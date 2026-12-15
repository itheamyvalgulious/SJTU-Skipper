<script setup lang="ts">
import { FolderOpen, Play, Trash2, X } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { SettingsResponse, StartClassRequest } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import {
  CLASS_PROCESSING_LABELS,
  classProcessingState,
} from "../../core/phaseStatus";
import { appStore } from "../../stores/app";
import PrepareProgress from "./PrepareProgress.vue";

const selection = ref<{ title?: string } | null>(null);
const busy = ref(false);
const error = ref("");
const autoNote = ref(true);
const chunksEnabled = ref<boolean | null>(null);
const savingChunks = ref(false);
const beginSettings = useLatestRequest();
async function loadChunkSetting(): Promise<void> {
  if (!appStore.can("settings.personal.read") || !appStore.can("notes.generate")) return;
  if (savingChunks.value) return;
  const current = beginSettings();
  try {
    const settings = await requestJson<SettingsResponse>("GET", "/api/settings");
    if (current())
      chunksEnabled.value =
        (settings.values["notes.chunks_enabled"] as boolean | undefined) ?? null;
  } catch (cause) {
    if (current()) appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
  }
}
async function setChunksEnabled(event: Event): Promise<void> {
  if (
    !appStore.can("settings.personal.read") ||
    !appStore.can("settings.personal.write") ||
    !appStore.can("notes.generate")
  )
    return;
  if (savingChunks.value) return;
  const current = beginSettings();
  savingChunks.value = true;
  try {
    const settings = await requestJson<SettingsResponse>("PUT", "/api/settings", {
      values: { "notes.chunks_enabled": (event.target as HTMLInputElement).checked },
    });
    chunksEnabled.value = settings.values["notes.chunks_enabled"] as boolean;
  } catch (cause) {
    if (!current()) return;
    appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
    (event.target as HTMLInputElement).checked = chunksEnabled.value === true;
  } finally {
    savingChunks.value = false;
  }
}
const classId = computed(() => appStore.state.selectedClassId);
const beginRead = useLatestRequest(classId);
const beginAction = useLatestRequest(classId);
const title = computed(
  () => selection.value?.title ?? String(prepare.value?.meta.title ?? classId.value),
);
const prepare = computed(() =>
  !appStore.can("scheduler.state.read")
    ? undefined
    : appStore.state.schedulerState.phases.find(
        (phase) =>
          phase.scope.kind === "class" &&
          phase.scope.id === classId.value &&
          phase.phase === "prepare",
      ),
);
const running = computed(() => !!prepare.value && prepare.value.state !== "completed");
const processingLabel = computed(() => {
  const state = classId.value
    ? classProcessingState(appStore.state.schedulerState.phases, classId.value)
    : undefined;
  return state ? CLASS_PROCESSING_LABELS[state] : "";
});
async function load(): Promise<void> {
  if (!appStore.can("input.course.read")) return;
  const id = classId.value;
  const current = beginRead();
  selection.value = null;
  error.value = "";
  if (!id) return;
  try {
    const result = await requestJson<{ title?: string }>(
      "GET",
      `/api/input/classes/${encodeURIComponent(id)}?resolve_media=false`,
    );
    if (current()) selection.value = result;
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
function openClass(): void {
  if (!appStore.can("input.media.read")) return;
  appStore.openPage({
    id: `class:${classId.value}`,
    title: title.value,
    kind: "class-player",
    props: { classId: classId.value },
  });
}
async function cancel(): Promise<void> {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.phase.cancel")) return;
  if (busy.value || !classId.value) return;
  const current = beginAction();
  busy.value = true;
  try {
    await requestJson(
      "POST",
      `/api/scheduler/phases/${encodeURIComponent(classId.value)}/prepare/cancel`,
    );
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}
async function start(): Promise<void> {
  if (!appStore.can("prepare.run")) return;
  if (busy.value || !classId.value) return;
  const current = beginAction();
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/prepare/classes/${encodeURIComponent(classId.value)}/start`, {
      auto_note: appStore.can("notes.generate") && autoNote.value,
    } satisfies StartClassRequest);
    if (!current() || !appStore.can("scheduler.state.read")) return;
    await appStore.refreshScheduler();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}
async function clearPrepare(): Promise<void> {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.output.clear")) return;
  if (busy.value || !classId.value) return;
  const current = beginAction();
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/prepare/output`,
    );
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}
const { invalidate } = useViewUpdates(load, () => false);
watch(classId, () => {
  selection.value = null;
  busy.value = false;
  error.value = "";
  invalidate();
});
useViewUpdates(loadChunkSetting, (event) => event.type === "settings.updated");
</script>

<template>
  <AppPanel v-if="appStore.can('input.course.read')" class="class-tab" title="课次">
    <p v-if="!classId">请先在课程列表中选择课次．</p>
    <template v-else>
      <h3>{{ title }}</h3>
      <p v-if="prepare && processingLabel" class="status">{{ processingLabel }}</p>
      <PrepareProgress v-if="prepare" :phase="prepare" />
      <AppFormField
        v-if="appStore.can('settings.personal.read') && appStore.can('notes.generate')"
        id="chunks-enabled"
        label="生成分段笔记"
        checkbox
      >
        <input
          id="chunks-enabled"
          type="checkbox"
          :checked="chunksEnabled === true"
          :disabled="
            !appStore.can('settings.personal.write') || chunksEnabled === null || savingChunks
          "
          @change="setChunksEnabled"
        >
      </AppFormField>
      <AppFormField
        v-if="appStore.can('notes.generate') && appStore.can('prepare.run')"
        id="auto-note"
        label="预处理后自动生成笔记"
        checkbox
      >
        <input id="auto-note" v-model="autoNote" type="checkbox" :disabled="busy || running">
      </AppFormField>
      <div class="class-actions">
        <AppButton
          v-if="appStore.can('input.media.read')"
          :icon="FolderOpen"
          variant="secondary"
          type="button"
          @click="openClass"
          >打开课次</AppButton
        >
        <AppButton
          :icon="Play"
          variant="primary"
          v-if="appStore.can('prepare.run') && !running"
          type="button"
          :disabled="busy"
          @click="start"
        >
          {{ busy ? "正在提交…" : "开始处理" }}
        </AppButton>
        <AppButton
          :icon="X"
          variant="secondary"
          v-else-if="
            appStore.can('scheduler.state.read') &&
            appStore.can('scheduler.phase.cancel') &&
            running
          "
          type="button"
          :disabled="busy"
          @click="cancel"
          >取消处理</AppButton
        >
        <AppButton
          v-if="appStore.can('scheduler.state.read') && appStore.can('scheduler.output.clear')"
          :icon="Trash2"
          variant="danger"
          type="button"
          :disabled="busy || running"
          @click="clearPrepare"
        >
          删除预处理输出
        </AppButton>
      </div>
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </AppPanel>
</template>

<style scoped>
.class-actions {
  display: grid;
  gap: 10px;
}
.class-actions :deep(.app-button) {
  width: 100%;
}
h3 {
  font-size: 0.95rem;
}
.error {
  color: var(--error);
}
</style>
