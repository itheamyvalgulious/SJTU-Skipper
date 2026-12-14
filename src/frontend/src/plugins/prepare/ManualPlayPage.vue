<script setup lang="ts">
import { Play } from "@lucide/vue";
import { ref } from "vue";
import { requestJson } from "../../api/client";
import type { ManualSourceRequest } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import VideoPlayer from "../../components/VideoPlayer.vue";
import { appStore } from "../../stores/app";

const title = ref("");
const source = ref("");
const kind = ref<"recording" | "live">("recording");
const autoNote = ref(true);
const playback = ref("");
const busy = ref(false);
const error = ref("");
async function submit(): Promise<void> {
  if (!appStore.can("prepare.run") || !appStore.can("prepare.source.add")) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await requestJson<{ class_id: string }>("POST", "/api/prepare/manual", {
      title: title.value,
      source: source.value,
      kind: kind.value,
      auto_note: appStore.can("notes.generate") && autoNote.value,
    } satisfies ManualSourceRequest);
    window.dispatchEvent(new Event("input:refresh"));
    if (!appStore.can("input.course.read") || !appStore.can("input.media.read")) return;
    appStore.openPage({
      id: `class:${result.class_id}`,
      title: title.value,
      kind: "class-player",
      props: { classId: result.class_id },
    });
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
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
      <label>标题<input v-model="title" required></label>
      <label
        >远程视频 URL 或媒体路径<input v-model="source" required placeholder="https://…"></label
      >
      <label for="manual-source-kind"
        >来源类型<AppSelect
          id="manual-source-kind"
          v-model="kind"
          :options="[
            { value: 'recording', label: '录播' },
            { value: 'live', label: '直播' },
          ]"
          aria-label="来源类型"
        /></label
      >
      <label v-if="appStore.can('notes.generate')" class="check"
        ><input v-model="autoNote" type="checkbox">自动生成笔记</label
      >
      <AppButton
        v-if="appStore.can('input.media.read')"
        :icon="Play"
        variant="secondary"
        type="button"
        :disabled="!source.trim() || source.startsWith('/')"
        @click="playback = source"
      >
        播放预览
      </AppButton>
      <AppButton :icon="Play" variant="primary" type="submit" :disabled="busy">{{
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
label {
  display: grid;
  gap: 0.3rem;
}
input:not([type="checkbox"]) {
  width: 100%;
  padding: 0.5rem;
}
.check {
  display: flex;
  align-items: center;
}
.error {
  color: var(--error);
}
</style>
