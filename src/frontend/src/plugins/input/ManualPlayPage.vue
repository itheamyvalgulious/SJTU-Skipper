<script setup lang="ts">
import { Play } from "@lucide/vue";
import { ref } from "vue";
import type { ManualSourceRequest } from "../../api/schemas";
import { requestJson } from "../../api/client";
import VideoPlayer from "../../components/VideoPlayer.vue";
import { appStore } from "../../stores/app";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
const title = ref("");
const source = ref("");
const kind = ref<"recording" | "live">("recording");
const autoNote = ref(true);
const playback = ref("");
const busy = ref(false);
const error = ref("");
async function submit(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    const result = await requestJson<{ class_id: string }>("POST", "/api/input/manual", {
      title: title.value,
      source: source.value,
      kind: kind.value,
      auto_note: autoNote.value,
    } satisfies ManualSourceRequest);
    appStore.selectClass(result.class_id);
    window.dispatchEvent(new Event("input:refresh"));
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
  <main class="manual-play">
    <h1>手动播放</h1>
    <form @submit.prevent="submit">
      <label>标题<input v-model="title" required></label>
      <label
        >播放地址或本地路径<input
          v-model="source"
          required
          placeholder="https://… 或 /path/video.mp4"
        ></label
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
      <label class="check"><input v-model="autoNote" type="checkbox">自动生成笔记</label>
      <AppButton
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
    <VideoPlayer v-if="playback" :src="playback" :live="kind === 'live'" />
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
