<script setup lang="ts">
import { computed, inject, onUnmounted, readonly, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppSelect from "../../components/AppSelect.vue";
import { viewActiveKey } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

interface Lecture {
  id: string;
  label: string;
  status: string;
  video: string | null;
  subtitles: string | null;
}

interface State {
  lectures: Lecture[];
  active: string | null;
  elapsed_seconds: number | null;
}

const state = ref<State>({ lectures: [], active: null, elapsed_seconds: null });
const selectedId = ref("");
const error = ref("");
const loading = ref(false);
const submitting = ref(false);
const selected = computed(() =>
  state.value.lectures.find((lecture) => lecture.id === selectedId.value),
);
const active = computed(() =>
  state.value.lectures.find((lecture) => lecture.id === state.value.active),
);
const options = computed(() => state.value.lectures.map(({ id, label }) => ({ value: id, label })));
let timer: ReturnType<typeof setTimeout> | undefined;
let closed = false;
const visible = inject(viewActiveKey, readonly(ref(true)));

async function refresh() {
  if (!appStore.can("manim_video.lecture.read")) return;
  if (loading.value || closed || !visible.value) return;
  clearTimeout(timer);
  loading.value = true;
  try {
    state.value = await requestJson<State>("GET", "/api/manim");
    if (!selected.value) {
      const current = state.value.lectures.find(
        (lecture) => lecture.id === `class:${appStore.state.selectedClassId}`,
      );
      selectedId.value = current?.id ?? state.value.lectures[0]?.id ?? "";
    }
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
    if (!closed && visible.value && state.value.active) timer = setTimeout(refresh, 4000);
  }
}

async function generate() {
  if (!appStore.can("manim_video.lecture.generate")) return;
  if (!selected.value || state.value.active || submitting.value || loading.value) return;
  submitting.value = true;
  try {
    await requestJson("POST", `/api/manim/${encodeURIComponent(selected.value.id)}/generate`);
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    submitting.value = false;
  }
}

watch(
  visible,
  (shown) => {
    if (shown && !submitting.value) void refresh();
    else clearTimeout(timer);
  },
  { immediate: true },
);
onUnmounted(() => {
  closed = true;
  clearTimeout(timer);
});
</script>

<template>
  <main v-if="appStore.can('manim_video.lecture.read')" class="manim-page">
    <h1>Manim 视频</h1>
    <p v-if="error" role="alert">{{ error }}</p>
    <AppFormField v-if="options.length" id="manim-lecture" label="已发布讲义">
      <AppSelect id="manim-lecture" v-model="selectedId" :options="options" />
    </AppFormField>
    <p v-else-if="!loading && !error">还没有已发布的知识讲义。请先在课程笔记页生成并发布讲义。</p>
    <div class="actions">
      <AppButton
        v-if="appStore.can('manim_video.lecture.generate') && selected"
        type="button"
        :disabled="loading || submitting || !!state.active"
        @click="generate"
      >
        生成精简视频
      </AppButton>
      <AppButton
        type="button"
        variant="secondary"
        :disabled="loading || submitting"
        @click="refresh"
      >
        刷新
      </AppButton>
    </div>
    <p v-if="active" role="status">
      {{ active.label }}，{{ active.status }}，已运行
      {{ Math.floor((state.elapsed_seconds ?? 0) / 60) }} 分钟
    </p>
    <p v-else-if="selected?.status" role="status">{{ selected.status }}</p>
    <video
      v-if="visible && selected?.video"
      :key="selected.video"
      controls
      preload="metadata"
      :src="selected.video"
    >
      <track
        v-if="selected.subtitles"
        kind="captions"
        :src="selected.subtitles"
        srclang="zh"
        label="中文字幕"
        default
      >
    </video>
  </main>
</template>

<style scoped>
.manim-page {
  padding: 1rem;
  overflow: auto;
}
.actions {
  display: flex;
  gap: 0.5rem;
  margin: 0.75rem 0;
}
video {
  display: block;
  width: 100%;
  max-width: 72rem;
}
</style>
