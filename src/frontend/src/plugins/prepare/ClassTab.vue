<script setup lang="ts">
import { FolderOpen, Play, Trash2, X } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { SettingsResponse, StartClassRequest } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import { useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";
import PrepareProgress from "./PrepareProgress.vue";

const selection = ref<{ title?: string } | null>(null);
const busy = ref(false);
const error = ref("");
const autoNote = ref(true);
const chunksEnabled = ref<boolean | null>(null);
const savingChunks = ref(false);
async function loadChunkSetting(): Promise<void> {
  const settings = await requestJson<SettingsResponse>("GET", "/api/settings");
  chunksEnabled.value = (settings.values["notes.chunks_enabled"] as boolean | undefined) ?? null;
}
async function setChunksEnabled(event: Event): Promise<void> {
  savingChunks.value = true;
  try {
    const settings = await requestJson<SettingsResponse>("PUT", "/api/settings", {
      values: { "notes.chunks_enabled": (event.target as HTMLInputElement).checked },
    });
    chunksEnabled.value = settings.values["notes.chunks_enabled"] as boolean;
  } catch (cause) {
    appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
    (event.target as HTMLInputElement).checked = chunksEnabled.value === true;
  } finally {
    savingChunks.value = false;
  }
}
const classId = computed(() => appStore.state.selectedClassId);
const title = computed(
  () => selection.value?.title ?? String(prepare.value?.meta.title ?? classId.value),
);
const prepare = computed(() =>
  appStore.state.schedulerState.phases.find(
    (phase) => phase.class_id === classId.value && phase.phase === "prepare",
  ),
);
const running = computed(() => !!prepare.value && prepare.value.state !== "completed");
async function load(): Promise<void> {
  const id = classId.value;
  selection.value = null;
  error.value = "";
  if (!id) return;
  try {
    const result = await requestJson<{ title?: string }>(
      "GET",
      `/api/input/classes/${encodeURIComponent(id)}?resolve_media=false`,
    );
    if (id === classId.value) selection.value = result;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
function openClass(): void {
  appStore.openPage({
    id: `class:${classId.value}`,
    title: title.value,
    kind: "class-player",
    props: { classId: classId.value },
  });
}
async function cancel(): Promise<void> {
  busy.value = true;
  try {
    await requestJson(
      "POST",
      `/api/scheduler/phases/${encodeURIComponent(classId.value)}/prepare/cancel`,
    );
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function start(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/prepare/classes/${encodeURIComponent(classId.value)}/start`, {
      auto_note: autoNote.value,
    } satisfies StartClassRequest);
    appStore.state.schedulerState = await requestJson("GET", "/api/scheduler/state");
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function clearPrepare(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/prepare/output`,
    );
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
const { schedule } = useViewUpdates(load, () => false);
watch(classId, schedule, { immediate: true });
const { schedule: scheduleChunkSetting } = useViewUpdates(
  loadChunkSetting,
  (event) => event.type === "settings.updated",
);
scheduleChunkSetting();
</script>

<template>
  <AppPanel class="class-tab" title="课次">
    <p v-if="!classId">请先在课程列表中选择课次．</p>
    <template v-else>
      <h3>{{ title }}</h3>
      <p v-if="prepare" class="status">
        {{
          prepare.state === "completed"
            ? "已完成"
            : prepare.state === "running"
              ? "进行中"
              : "未开始"
        }}
      </p>
      <PrepareProgress v-if="prepare" :phase="prepare" />
      <AppFormField id="chunks-enabled" label="生成分段笔记" checkbox>
        <input
          id="chunks-enabled"
          type="checkbox"
          :checked="chunksEnabled === true"
          :disabled="chunksEnabled === null || savingChunks"
          @change="setChunksEnabled"
        >
      </AppFormField>
      <AppFormField id="auto-note" label="预处理后自动生成笔记" checkbox>
        <input id="auto-note" v-model="autoNote" type="checkbox" :disabled="busy || running">
      </AppFormField>
      <div class="class-actions">
        <AppButton :icon="FolderOpen" variant="secondary" type="button" @click="openClass"
          >打开课次</AppButton
        >
        <AppButton
          :icon="Play"
          variant="primary"
          v-if="!running"
          type="button"
          :disabled="busy"
          @click="start"
        >
          {{ busy ? "正在提交…" : "开始处理" }}
        </AppButton>
        <AppButton
          :icon="X"
          variant="secondary"
          v-else
          type="button"
          :disabled="busy"
          @click="cancel"
          >取消处理</AppButton
        >
        <AppButton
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
