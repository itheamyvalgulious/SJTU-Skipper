<script setup lang="ts">
import { RefreshCw } from "@lucide/vue";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import VideoPlayer from "../../components/VideoPlayer.vue";
import { classPanels } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const loading = ref(false);
const view = ref("main");
let requestId = 0;
const props = defineProps<{ classId: string }>();
interface ClassMedia {
  title: string;
  kind?: string;
  source_kind?: string;
  mode?: string;
  stream_parts: { main?: string; screen?: string }[];
  recording_parts?: { begin?: string; end?: string }[];
}
const media = ref<ClassMedia | null>(null);
const error = ref("");
const part = ref(0);
const parts = computed(() => {
  const value = media.value;
  if (!value) return [];
  return value.stream_parts.map((streams, index) => {
    const main = streams.main;
    const screen = streams.screen;
    const time = value.recording_parts?.[index];
    const range =
      time?.begin && time.end ? `（${time.begin.slice(11, 16)}–${time.end.slice(11, 16)}）` : "";
    return {
      index,
      label: `第 ${index + 1} 节${range}`,
      views: [
        ...(main ? [{ id: "main", label: "课堂画面", src: main }] : []),
        ...(screen && screen !== main ? [{ id: "screen", label: "屏幕画面", src: screen }] : []),
      ],
    };
  });
});
const selectedPart = computed(() => parts.value[part.value]);
const selectedView = computed(
  () =>
    selectedPart.value?.views.find((item) => item.id === view.value) ??
    selectedPart.value?.views[0],
);
watch(part, () => {
  view.value = "main";
});
const live = computed(() =>
  [media.value?.kind, media.value?.source_kind, media.value?.mode].includes("live"),
);
async function refresh(): Promise<void> {
  if (!appStore.can("input.course.read") || !appStore.can("input.media.read")) return;
  const id = props.classId;
  const request = ++requestId;
  loading.value = true;
  error.value = "";
  media.value = null;
  try {
    const result = await requestJson<ClassMedia>(
      "GET",
      `/api/input/classes/${encodeURIComponent(id)}`,
    );
    if (request !== requestId) return;
    media.value = result;
    if (part.value >= parts.value.length) part.value = 0;
  } catch (cause) {
    if (request === requestId) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (request === requestId) loading.value = false;
  }
}
onBeforeUnmount(() => {
  ++requestId;
});
watch(
  () => props.classId,
  () => {
    part.value = 0;
    view.value = "main";
    void refresh();
  },
  { immediate: true },
);
</script>
<template>
  <main
    v-if="appStore.can('input.course.read') && appStore.can('input.media.read')"
    class="class-player"
  >
    <header>
      <h1>{{ media?.title || "课次播放" }}</h1>
      <AppButton
        variant="secondary"
        :icon="RefreshCw"
        type="button"
        :disabled="loading"
        @click="refresh"
        icon-only
        aria-label="刷新视频"
        title="刷新视频"
      />
    </header>
    <AppPanel
      class="media-panel"
      title="媒体"
      :aria-busy="loading"
      :data-media-state="loading ? 'loading' : error ? 'error' : selectedView ? 'ready' : 'empty'"
    >
      <p v-if="loading" role="status">正在解析媒体来源…</p>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <template v-else-if="media">
        <div v-if="parts.length > 1" class="part-tabs" role="tablist" aria-label="课次分节">
          <AppButton
            v-for="item in parts"
            :key="item.index"
            role="tab"
            :variant="part === item.index ? 'primary' : 'text'"
            :aria-selected="part === item.index"
            :data-media-part="item.index"
            @click="part = item.index"
            >{{
              item.label
            }}</AppButton
          >
        </div>
        <AppFormField
          v-if="selectedPart && selectedPart.views.length > 1"
          id="media-view"
          label="播放画面"
        >
          <AppSelect
            id="media-view"
            v-model="view"
            :options="selectedPart.views.map((item) => ({ value: item.id, label: item.label }))"
          />
        </AppFormField>
        <VideoPlayer
          v-if="selectedView"
          :key="`${classId}:${part}:${selectedView.id}:${selectedView.src}`"
          :src="selectedView.src"
          :live="live"
        />
        <p v-else>没有可播放的媒体来源．</p>
      </template>
    </AppPanel>
    <component
      v-for="panel in classPanels"
      :key="panel.id"
      :is="panel.component"
      :class-id="classId"
    />
  </main>
</template>
<style scoped>
.class-player {
  padding: 1rem;
  min-width: 0;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
}
h1 {
  font-size: 1.2rem;
}
[role="alert"] {
  color: var(--error);
}
.media-panel {
  margin-block: 16px;
}
.part-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
}
</style>
