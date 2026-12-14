<script setup lang="ts">
import { computed, onBeforeUnmount, shallowRef, watch } from "vue";
import type { DocEntry } from "../../api/schemas";
import AppPanel from "../../components/AppPanel.vue";
import { headings, parseMarkdown } from "../../components/markdown";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";
import {
  documentGroupKey,
  fetchContent,
  fetchDocuments,
  groupDocuments,
  openDocument,
  preferredDocument,
} from "./documents";
import { activeToc, headingPrefix, type TocEntry } from "./navigation";

const reader = computed(() => appStore.activePage.value?.kind === "reader");
const source = computed(() => (reader.value ? "" : appStore.state.selectedClassId));
const fallback = shallowRef<{ doc: DocEntry; items: TocEntry[] }>();
const toc = computed(() =>
  reader.value
    ? activeToc.value?.pageId === appStore.state.activePageId
      ? activeToc.value
      : undefined
    : fallback.value,
);
let markdown = "";
async function refresh() {
  if (!appStore.can("reader.document.read")) return;
  const current = beginRead();
  const id = source.value;
  if (!id) return;
  try {
    const { documents } = await fetchDocuments(id);
    if (!appStore.can("reader.document.read")) return;
    if (!current()) return;
    const doc = preferredDocument(groupDocuments(documents));
    if (!doc) {
      fallback.value = undefined;
      markdown = "";
      return;
    }
    const result = await fetchContent(id, doc);
    if (!current() || (doc.key === fallback.value?.doc.key && markdown === result.markdown)) return;
    markdown = result.markdown;
    fallback.value = {
      doc,
      items: headings(
        parseMarkdown(markdown, headingPrefix(`reader:${id}:${documentGroupKey(doc)}`, doc.key)),
      ),
    };
  } catch (error) {
    if (current()) {
      fallback.value = undefined;
      appStore.toast(error instanceof Error ? error.message : String(error), "error");
    }
  }
}
const { invalidate, active } = useViewUpdates(
  refresh,
  (event) =>
    (event.type === "reader.updated" || event.type === "scheduler.updated") &&
    !!source.value &&
    (!event.payload.class_id || event.payload.class_id === source.value),
);
const beginRead = useLatestRequest(source, active);
watch(
  [source, active],
  () => {
    fallback.value = undefined;
    markdown = "";
    invalidate();
  },
  { immediate: true },
);
let stopJump: (() => void) | undefined;
onBeforeUnmount(() => stopJump?.());
function jump(id: string) {
  stopJump?.();
  const selected = fallback.value;
  if (!selected) {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  openDocument(source.value, selected.doc);
  const pageId = appStore.state.activePageId;
  stopJump = watch(
    [appStore.activePage, activeToc],
    () => {
      if (appStore.state.activePageId !== pageId) {
        stopJump?.();
        return;
      }
      if (activeToc.value?.pageId !== pageId || !activeToc.value.items.length) return;
      document.getElementById(id)?.scrollIntoView({ block: "start" });
      stop();
    },
    { flush: "post" },
  );
}
</script>
<template>
  <AppPanel v-if="appStore.can('reader.document.read')" class="reader-toc" title="目录">
    <p v-if="!toc?.items.length">暂无目录．</p>
    <nav v-else aria-label="目录">
      <button
        v-for="item in toc.items"
        :data-heading-id="item.id"
        :key="item.id"
        type="button"
        :style="{ paddingInlineStart: `${0.6 + (item.level - 1) * 0.8}rem` }"
        @click="jump(item.id)"
      >
        {{ item.title }}
      </button>
    </nav>
  </AppPanel>
</template>
<style scoped>
p {
  color: var(--muted);
}
nav {
  display: grid;
  gap: 0.2rem;
}
button {
  border: 0;
  text-align: left;
  background: transparent;
  line-height: 1.5;
  padding-block: 0.4rem;
}
button:hover {
  background: var(--surface-subtle);
}
</style>
