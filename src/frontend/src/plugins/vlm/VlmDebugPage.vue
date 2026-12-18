<script setup lang="ts">
import { RefreshCw } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { BoardEntry, VlmFeedResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const classId = computed(() => appStore.state.selectedClassId);
const feed = ref<VlmFeedResponse>({ class_id: "", entries: [], items: [] });
const error = ref("");
const beginRead = useLatestRequest(classId);
async function refresh() {
  if (!appStore.can("vlm.board.read")) return;
  const current = beginRead();
  if (!classId.value) {
    feed.value = { class_id: "", entries: [], items: [] };
    return;
  }
  try {
    const result = await requestJson<VlmFeedResponse>(
      "GET",
      `/api/vlm/${encodeURIComponent(classId.value)}`,
    );
    if (!current() || result.class_id !== classId.value) return;
    error.value = "";
    feed.value = result;
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
const { invalidate } = useViewUpdates(
  refresh,
  (event) =>
    (event.type === "vlm.updated" &&
      (!event.payload.class_id || event.payload.class_id === classId.value)) ||
    (event.type === "scheduler.updated" &&
      event.payload.phases.some(
        (phase) => phase.phase === "prepare" && phase.scope.id === classId.value,
      )),
);
function imageUrl(entry: BoardEntry): string | null {
  const file = entry.image_path;
  if (!file) return null;
  const phase = entry.phase ?? "prepare";
  const query = entry.step_id ? `?step_id=${encodeURIComponent(entry.step_id)}` : "";
  return `/api/files/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase)}/${file.split("/").map(encodeURIComponent).join("/")}${query}`;
}
watch(classId, () => {
  feed.value = { class_id: "", entries: [], items: [] };
  error.value = "";
  invalidate();
});
</script>
<template>
  <main v-if="appStore.can('vlm.board.read')" class="debug-page">
    <h1>VLM 调试</h1>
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
    <article v-for="(entry, index) in feed.entries" :key="index">
      <img v-if="imageUrl(entry)" :src="imageUrl(entry) ?? undefined" alt="VLM 识别图像预览">
      <pre>{{ JSON.stringify(entry,null,2) }}</pre>
    </article>
    <p v-if="!feed.entries.length">暂无板书识别结果．请选择课次并开始处理．</p>
  </main>
</template>
<style scoped>
.debug-page {
  padding: 1rem;
  overflow: auto;
}
article {
  border-bottom: 1px solid var(--border, #ccc);
  padding: 0.75rem 0;
}
img {
  display: block;
  max-width: 100%;
  max-height: 28rem;
  object-fit: contain;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
