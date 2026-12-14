<script setup lang="ts">
import { RefreshCw } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { SttFeedResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import { useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const classId = computed(() => appStore.state.selectedClassId);
const feed = ref<SttFeedResponse>({ class_id: "", entries: [], items: [] });
const error = ref("");
async function refresh() {
  if (!appStore.can("stt.transcript.read")) return;
  const requestedClassId = classId.value;
  if (!classId.value) {
    feed.value = { class_id: "", entries: [], items: [] };
    return;
  }
  try {
    const result = await requestJson<SttFeedResponse>(
      "GET",
      `/api/stt/${encodeURIComponent(classId.value)}`,
    );
    error.value = "";
    if (requestedClassId !== classId.value) return;
    feed.value = result;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
const { schedule } = useViewUpdates(
  refresh,
  (event) =>
    event.type === "stt.updated" &&
    (!event.payload.class_id || event.payload.class_id === classId.value),
);
watch(classId, schedule, { immediate: true });
</script>
<template>
  <main v-if="appStore.can('stt.transcript.read')" class="debug-page">
    <h1>STT 调试</h1>
    <AppButton
      variant="secondary"
      :icon="RefreshCw"
      type="button"
      @click="refresh"
      icon-only
      aria-label="刷新"
      title="刷新"
    />
    <p v-if="error" role="alert">{{ error }}</p>
    <pre
      v-for="(entry, index) in feed.entries"
      :key="index"
    >{{ JSON.stringify(entry,null,2) }}</pre>
    <p v-if="!feed.entries.length">暂无转写．请选择课次并开始处理．</p>
  </main>
</template>
<style scoped>
.debug-page {
  padding: 1rem;
  overflow: auto;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--border, #ccc);
  padding: 0.5rem 0;
}
</style>
