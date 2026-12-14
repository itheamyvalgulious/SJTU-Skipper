<script setup lang="ts">
import { computed, inject, onUnmounted, readonly, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppProgress from "../../components/AppProgress.vue";
import AppSelect from "../../components/AppSelect.vue";
import { viewActiveKey } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";
import ManimLog from "./ManimLog.vue";

interface Lecture {
  id: string;
  run_id: string | null;
  label: string;
  status: string;
  video: string | null;
  subtitles: string | null;
  active: boolean;
  elapsed_seconds: number | null;
  progress: { completed: number; total: number } | null;
}

interface State {
  lectures: Lecture[];
}

const state = ref<State>({ lectures: [] });
const selectedId = ref("");
const error = ref("");
const loading = ref(false);
const submitting = ref(new Set<string>());
const selected = computed(() =>
  state.value.lectures.find((lecture) => lecture.id === selectedId.value),
);
const active = computed(() => state.value.lectures.some((lecture) => lecture.active));
const options = computed(() => state.value.lectures.map(({ id, label }) => ({ value: id, label })));
let timer: ReturnType<typeof setTimeout> | undefined;
let closed = false;
let revision = 0;
const visible = inject(viewActiveKey, readonly(ref(true)));

async function refresh() {
  if (!appStore.can("manim_video.lecture.read")) return;
  if (closed || !visible.value) return;
  const request = ++revision;
  clearTimeout(timer);
  loading.value = true;
  try {
    const result = await requestJson<State>("GET", "/api/manim");
    if (request !== revision) return;
    state.value = result;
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
    if (request === revision) loading.value = false;
    if (request === revision && !closed && visible.value && active.value)
      timer = setTimeout(refresh, 4000);
  }
}

async function generate() {
  if (!appStore.can("manim_video.lecture.generate")) return;
  const lecture = selected.value;
  if (!lecture || lecture.active || submitting.value.has(lecture.id)) return;
  submitting.value.add(lecture.id);
  try {
    await requestJson("POST", `/api/manim/${encodeURIComponent(lecture.id)}/generate`);
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    submitting.value.delete(lecture.id);
  }
}

watch(
  visible,
  (shown) => {
    if (shown) void refresh();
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
    <p v-else-if="!loading && !error">暂无已发布的知识讲义．</p>
    <div class="actions">
      <AppButton
        v-if="appStore.can('manim_video.lecture.generate') && selected"
        type="button"
        :disabled="selected.active || submitting.has(selected.id)"
        @click="generate"
      >
        生成精简视频
      </AppButton>
      <AppButton type="button" variant="secondary" :disabled="loading" @click="refresh">
        刷新
      </AppButton>
    </div>
    <p v-if="selected?.status" role="status">
      {{ selected.status
      }}<span v-if="selected.elapsed_seconds !== null"
        >，已用 {{ selected.elapsed_seconds }} 秒</span
      >
    </p>
    <AppProgress
      v-if="selected?.active"
      :value="selected.progress?.completed"
      :max="selected.progress?.total ?? 1"
    />
    <ManimLog
      v-if="selected?.run_id && appStore.can('agent.log.read')"
      :key="JSON.stringify([selected.id, selected.run_id])"
      :lecture-id="selected.id"
      :run-id="selected.run_id"
      :active="selected.active"
    />
    <video
      v-if="visible && selected?.video"
      :key="selected.video + selected.active"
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
