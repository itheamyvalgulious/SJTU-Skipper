<script setup lang="ts">
import RemoteVideoFields from "../../components/RemoteVideoFields.vue";
import { Play } from "@lucide/vue";
import { computed, ref } from "vue";
import { requestJson } from "../../api/client";
import type { ManualSourceRequest } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";

import VideoPlayer from "../../components/VideoPlayer.vue";
import { formatMediaError } from "../../core/mediaErrors";
import { useLatestRequest } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const title = ref("");
const source = ref("");
const kind = ref<"recording" | "live">("recording");
const autoNote = ref(true);
const playback = ref("");
const beginSubmit = useLatestRequest();
const validSource = computed(
  () => /^https?:\/\//i.test(source.value.trim()) && URL.canParse(source.value.trim()),
);
const busy = ref(false);
const error = ref("");
async function submit(): Promise<void> {
  if (!appStore.can("prepare.run") || !appStore.can("prepare.source.add")) return;
  if (busy.value || !validSource.value) return;
  const current = beginSubmit();
  busy.value = true;
  error.value = "";
  try {
    const result = await requestJson<{ class_id: string }>("POST", "/api/prepare/manual", {
      title: title.value,
      source: source.value.trim(),
      kind: kind.value,
      auto_note: appStore.can("notes.generate") && autoNote.value,
    } satisfies ManualSourceRequest);
    if (!current()) return;
    window.dispatchEvent(new Event("input:refresh"));
    if (!appStore.can("input.course.read") || !appStore.can("input.media.read")) return;
    appStore.openPage({
      id: `class:${result.class_id}`,
      title: title.value,
      kind: "class-player",
      props: { classId: result.class_id },
    });
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : String(cause);
    appStore.logDebugError(message);
    error.value = formatMediaError(message);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <main
    v-if="appStore.can('prepare.run') && appStore.can('prepare.source.add')"
    class="manual-play"
  >
    <h1>远程 URL 视频</h1>
    <form @submit.prevent="submit">
      <RemoteVideoFields
        v-model:source="source"
        v-model:title="title"
        v-model:kind="kind"
        v-model:auto-note="autoNote"
        :busy="busy"
        required-title
      />
      <AppButton
        v-if="appStore.can('input.media.read')"
        :icon="Play"
        variant="secondary"
        type="button"
        :disabled="!validSource"
        @click="playback = source.trim()"
      >
        播放预览
      </AppButton>
      <AppButton :icon="Play" variant="primary" type="submit" :disabled="busy || !validSource">{{
        busy ? "正在处理…" : "开始处理"
      }}</AppButton>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <VideoPlayer
      v-if="appStore.can('input.media.read') && playback"
      :src="playback"
      :live="kind === 'live'"
    />
  </main>
</template>

<style scoped>
.manual-play {
  padding: 1rem;
  color: var(--fg);
}
form {
  display: grid;
  gap: 0.75rem;
  max-width: 42rem;
  margin-bottom: 1rem;
}

.error {
  color: var(--error);
}
</style>
