<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { Maximize2, Minimize2 } from "@lucide/vue";
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import { requestJson } from "../../api/client";
import type { DocEntry, DocumentContentResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import MarkdownView from "../../components/MarkdownView.vue";
import QaThread from "../../components/QaThread.vue";
import { selectionActions } from "../../core/pluginRegistry";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore, courseName } from "../../stores/app";
import {
  categoryTitle,
  documentCategory,
  documentGroupKey,
  documentTitle,
  fetchContent,
  fetchDocuments,
  groupDocuments,
  preferredDocument,
} from "./documents";
import { activeToc, headingPrefix as prefix, type TocEntry } from "./navigation";

const props = defineProps<{
  pageId: string;
  classId?: string;
  courseId?: string;
  scopeKind?: "class" | "course";
  activeKey?: string;
}>();
const currentToc = ref<TocEntry[]>([]);
const isActive = computed(() => appStore.state.activePageId === props.pageId);
const isFullscreen = ref(false);
function toggleFullscreen(): void {
  isFullscreen.value = !isFullscreen.value;
}
function onFullscreenKeydown(event: KeyboardEvent): void {
  if (event.key !== "Escape" || !isFullscreen.value) return;
  const target = event.target as HTMLElement | null;
  if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
  isFullscreen.value = false;
}
watch(isActive, (active) => {
  if (!active) isFullscreen.value = false;
});
const documentRoot = ref<HTMLElement | null>(null);
const parentQaId = ref<string>();
const question = ref("");
const intensity = ref("instant");
const asking = ref(false);
const submitting = ref(false);
const selectedBlock = shallowRef<Element | null>(null);
const editorTarget = shallowRef<HTMLElement | null>(null);

type DocumentItem = DocEntry;
const effectiveScopeKind = computed<"class" | "course">(() =>
  props.scopeKind === "course" || (!props.classId && Boolean(props.courseId)) ? "course" : "class",
);
const classId = computed(() =>
  effectiveScopeKind.value === "course"
    ? props.courseId || props.classId || ""
    : (props.classId ?? appStore.state.selectedClassId),
);
const visualOnly = ref(false);
const documents = ref<DocumentItem[]>([]);
const selectedPath = ref("");
function emptyContent(): DocumentContentResponse {
  return { markdown: "", graph_versions: {}, qa_items: [], readonly: false };
}
const content = ref<DocumentContentResponse>(emptyContent());
const loading = ref(false);
const loadingDocuments = ref(false);
const error = ref("");
const selectedText = ref("");
const selectedBefore = ref("");
const selectedAfter = ref("");
const selectedDoc = computed(() => documents.value.find((item) => item.key === selectedPath.value));
const markdown = computed(() => content.value.markdown);
const qaItems = computed(() => (appStore.can("ask.question.read") ? content.value.qa_items : []));

const documentGroups = computed(() => groupDocuments(documents.value));
const selectedGroup = computed(() => {
  if (!selectedDoc.value) return;
  const key = documentGroupKey(selectedDoc.value);
  return documentGroups.value.find((group) => group.key === key);
});
function selectGroup(key: string): void {
  const group = documentGroups.value.find((item) => item.key === key);
  const category = selectedDoc.value && documentCategory(selectedDoc.value);
  selectedPath.value =
    group?.documents.find((doc) => documentCategory(doc) === category)?.key ??
    group?.documents[0]?.key ??
    "";
}
function syncNavigation(): void {
  const doc = selectedDoc.value;
  const page = appStore.state.openPages.find((item) => item.id === props.pageId);
  if (!doc || !page || page.kind !== "reader" || !isActive.value) return;
  page.props.activeKey = doc.key;
  page.title =
    effectiveScopeKind.value === "course"
      ? `${courseName(classId.value)} · ${documentTitle(doc)}`
      : documentTitle(doc);
}
const beginRefresh = useLatestRequest(classId, effectiveScopeKind, selectedPath, asking, isActive);
const beginContent = useLatestRequest(classId, effectiveScopeKind, selectedPath, asking);
const beginQuestion = useLatestRequest(classId, effectiveScopeKind, selectedPath);
async function loadDocuments(current: () => boolean): Promise<void> {
  if (!appStore.can("reader.document.read")) return;
  if (effectiveScopeKind.value === "course" && !appStore.can("semester.review.read")) return;
  const requestedClassId = classId.value;
  const requestedScope = effectiveScopeKind.value;
  if (!requestedClassId) {
    documents.value = [];
    content.value = emptyContent();
    loadingDocuments.value = false;
    return;
  }
  if (!documents.value.length) loadingDocuments.value = true;
  try {
    const result = await fetchDocuments(requestedClassId, requestedScope);
    if (!current()) return;
    error.value = "";
    documents.value = result.documents;
    visualOnly.value = result.visualOnly;
    if (!selectedDoc.value)
      selectedPath.value =
        documents.value.find((item) => item.key === props.activeKey)?.key ??
        preferredDocument(documentGroups.value)?.key ??
        "";
    syncNavigation();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) loadingDocuments.value = false;
  }
}
async function loadContent(): Promise<void> {
  if (!appStore.can("reader.document.read")) return;
  if (effectiveScopeKind.value === "course" && !appStore.can("semester.review.read")) return;
  const doc = selectedDoc.value;
  if (!doc || !classId.value) {
    content.value = emptyContent();
    return;
  }
  const requestedClassId = classId.value;
  const requestedScope = effectiveScopeKind.value;
  const isCurrent = beginContent();
  loading.value = true;
  error.value = "";
  try {
    const result = await fetchContent(requestedClassId, doc, requestedScope);
    if (isCurrent()) content.value = result;
  } catch (cause) {
    if (isCurrent()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (isCurrent()) loading.value = false;
  }
}
function captureSelection(): void {
  if (asking.value || !isActive.value || effectiveScopeKind.value === "course") return;
  const selection = window.getSelection();
  selectedText.value = "";
  parentQaId.value = undefined;
  selectedBlock.value = null;
  if (!selection?.rangeCount || !documentRoot.value) return;
  const range = selection.getRangeAt(0);
  if (!documentRoot.value.contains(range.commonAncestorContainer)) return;
  const source = range.startContainer.parentElement?.closest<HTMLElement>("[data-anchor-source]");
  const endSource = range.endContainer.parentElement?.closest<HTMLElement>("[data-anchor-source]");
  if (!source || source !== endSource) return;
  const start = source.closest<HTMLElement>("[data-qa-id]");
  selectedText.value = selection.toString().trim();
  parentQaId.value = start?.dataset.qaId;
  const block = range.endContainer.parentElement?.closest(
    "p,li,pre,blockquote,h1,h2,h3,h4,h5,h6,table,aside",
  );
  selectedBlock.value = block && source.contains(block) ? block : source;
  const before = range.cloneRange();
  before.selectNodeContents(source);
  before.setEnd(range.startContainer, range.startOffset);
  const after = range.cloneRange();
  after.selectNodeContents(source);
  after.setStart(range.endContainer, range.endOffset);
  const beforeText = before.cloneContents();
  const afterText = after.cloneContents();
  for (const card of beforeText.querySelectorAll("[data-qa-id]")) card.remove();
  for (const card of afterText.querySelectorAll("[data-qa-id]")) card.remove();
  const node = range.commonAncestorContainer;
  const element = node instanceof Element ? node : node.parentElement;
  const supplement = element?.closest(".md-fill-inline, .md-note-marker");
  const context = (beforeText.textContent ?? "").slice(-120);
  selectedBefore.value = supplement
    ? context + (supplement.classList.contains("md-extra") ? "\n::: extra\n" : "\n::: fill\n")
    : context;
  selectedAfter.value = (afterText.textContent ?? "").slice(0, 120);
}
async function runAction(action: (typeof selectionActions)[number]): Promise<void> {
  if (!appStore.can("ask.question.read") || !appStore.can("ask.question.create")) return;
  const doc = selectedDoc.value;
  if (
    !doc ||
    !selectedText.value ||
    content.value.readonly ||
    !isActive.value ||
    effectiveScopeKind.value === "course" ||
    !selectionActions.includes(action) ||
    !action.permissions.every(appStore.can)
  )
    return;
  try {
    await action.run({
      text: selectedText.value,
      before: selectedBefore.value,
      after: selectedAfter.value,
      classId: classId.value,
      targetPath: doc.path,
      ...(parentQaId.value ? { parentQaId: parentQaId.value } : {}),
    });
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function openAsk(event: Event): Promise<void> {
  if (!appStore.can("ask.question.read") || !appStore.can("ask.question.create")) return;
  const detail = (event as CustomEvent<{ classId: string; targetPath: string; intensity: string }>)
    .detail;
  if (
    asking.value ||
    !isActive.value ||
    content.value.readonly ||
    effectiveScopeKind.value === "course" ||
    detail.classId !== classId.value ||
    detail.targetPath !== selectedDoc.value?.path
  )
    return;
  if (!selectedBlock.value?.isConnected) return;
  const target = document.createElement("div");
  selectedBlock.value.after(target);
  editorTarget.value = target;
  intensity.value = detail.intensity;
  asking.value = true;
  await nextTick();
  target.querySelector("textarea")?.focus({ preventScroll: true });
}
async function submitAsk(): Promise<void> {
  if (!appStore.can("ask.question.read") || !appStore.can("ask.question.create")) return;
  if (
    !selectedDoc.value ||
    !question.value.trim() ||
    !asking.value ||
    submitting.value ||
    content.value.readonly ||
    effectiveScopeKind.value === "course" ||
    !isActive.value
  )
    return;
  const current = beginQuestion();
  submitting.value = true;
  try {
    await requestJson("POST", `/api/ask/${encodeURIComponent(classId.value)}`, {
      question: question.value.trim(),
      target_path: selectedDoc.value.path,
      anchor_quote: selectedText.value,
      before: selectedBefore.value,
      after: selectedAfter.value,
      parent_qa_id: parentQaId.value ?? null,
      intensity: intensity.value,
    });
    if (!current()) return;
    question.value = "";
    asking.value = false;
    selectedText.value = "";
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) submitting.value = false;
  }
}
const headingPrefix = computed(() => prefix(props.pageId, selectedPath.value));
const baseUrl = computed(() => {
  const doc = selectedDoc.value;
  if (!doc?.phase || doc.source_kind === "draft") return undefined;
  return `/api/files/${encodeURIComponent(classId.value)}/${encodeURIComponent(doc.phase)}/${doc.path.split("/").map(encodeURIComponent).join("/")}${effectiveScopeKind.value === "course" ? "?scope_kind=course" : ""}`;
});
const graphUrls = computed(() => {
  const doc = selectedDoc.value;
  if (
    doc?.phase !== "note" ||
    !(doc.source_kind === "published" || (doc.source_kind === "draft" && doc.step_id === "write"))
  )
    return undefined;
  const root = `/api/files/${encodeURIComponent(classId.value)}/note/`;
  const urls: Record<string, string> = {};
  for (const [path, version] of Object.entries(content.value.graph_versions)) {
    const params = new URLSearchParams({ v: version });
    if (doc.source_kind === "draft") params.set("step_id", "write");
    if (effectiveScopeKind.value === "course") params.set("scope_kind", "course");
    urls[path] = `${root}${path.split("/").map(encodeURIComponent).join("/")}?${params}`;
  }
  return urls;
});
watch(
  [isActive, currentToc, selectedDoc],
  () => {
    if (isActive.value)
      activeToc.value = {
        pageId: props.pageId,
        title: selectedDoc.value?.title ?? "笔记",
        items: selectedDoc.value ? currentToc.value : [],
      };
  },
  { immediate: true },
);
async function refresh(): Promise<void> {
  if (asking.value) return;
  const current = beginRefresh();
  await loadDocuments(current);
  if (current() && !error.value) await loadContent();
}
const { schedule, invalidate } = useViewUpdates(
  refresh,
  (event) =>
    (event.type === "reader.updated" || event.type === "scheduler.updated") &&
    (!event.payload.class_id || event.payload.class_id === classId.value),
);
watch(
  () => props.activeKey,
  (key) => {
    selectedPath.value = key ?? "";
  },
  { immediate: true },
);
watch([classId, effectiveScopeKind], () => {
  documents.value = [];
  visualOnly.value = false;
  loadingDocuments.value = Boolean(classId.value);
});
watch([selectedPath, classId, effectiveScopeKind], () => {
  loading.value = false;
  error.value = "";
  currentToc.value = [];
  content.value = emptyContent();
  selectedText.value = "";
  selectedBlock.value = null;
  parentQaId.value = undefined;
  question.value = "";
  submitting.value = false;
  asking.value = false;
  syncNavigation();
  invalidate();
});
watch(asking, async (open) => {
  if (open) {
    loading.value = false;
    return;
  }
  const target = editorTarget.value;
  editorTarget.value = null;
  await nextTick();
  target?.remove();
  schedule();
});
onMounted(() => {
  window.addEventListener("reader:ask", openAsk);
  window.addEventListener("keydown", onFullscreenKeydown);
  document.addEventListener("selectionchange", captureSelection);
});
onUnmounted(() => {
  window.removeEventListener("reader:ask", openAsk);
  window.removeEventListener("keydown", onFullscreenKeydown);
  document.removeEventListener("selectionchange", captureSelection);
  editorTarget.value?.remove();
  if (activeToc.value?.pageId === props.pageId) activeToc.value = undefined;
});
</script>

<template>
  <main
    v-if="
      (effectiveScopeKind !== 'course' || appStore.can('semester.review.read')) &&
      appStore.can('reader.document.read')
    "
    class="reader-page"
    :class="{ 'is-fullscreen': isFullscreen }"
  >
    <header>
      <AppSelect
        :model-value="selectedGroup?.key ?? ''"
        @update:model-value="selectGroup"
        class="document-select"
        :options="documentGroups.map((group) => ({ value: group.key, label: group.title }))"
        :disabled="!documentGroups.length"
        aria-label="选择笔记"
      />
      <AppSelect
        v-model="selectedPath"
        :options="
          (selectedGroup?.documents ?? []).map((doc) => ({
            value: doc.key,
            label: categoryTitle(doc),
          }))
        "
        :disabled="!selectedGroup"
        aria-label="选择笔记类别"
      />
      <span v-if="visualOnly" class="visual-only-chip" data-testid="reader-visual-only"
        >仅画面（STT 额度不足/未启用）</span
      >
      <AppButton
        type="button"
        variant="text"
        size="sm"
        class="fullscreen-btn"
        :icon="isFullscreen ? Minimize2 : Maximize2"
        :title="isFullscreen ? '退出全屏 (Esc)' : '全屏阅读'"
        :aria-label="isFullscreen ? '退出全屏' : '全屏阅读'"
        data-testid="reader-fullscreen-btn"
        @click="toggleFullscreen"
      >
        {{ isFullscreen ? "退出全屏" : "全屏" }}
      </AppButton>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="(loadingDocuments || loading) && !markdown">正在加载…</p>
    <template v-if="selectedDoc">
      <section ref="documentRoot" class="document">
        <MarkdownView
          :source="markdown"
          :base-url="baseUrl"
          :graph-urls="graphUrls"
          :heading-prefix="headingPrefix"
          @toc="currentToc = $event"
          :anchors="qaItems.filter((item) => !item.parent_qa_id)"
        >
          <template #anchor="{ id }">
            <QaThread
              v-if="appStore.can('ask.question.read')"
              :items="qaItems"
              :path="selectedDoc.path"
              :class-id="classId"
              :item-id="id"
              @refresh="schedule"
            />
          </template>
        </MarkdownView>
        <div
          v-if="
            appStore.can('ask.question.read') &&
            appStore.can('ask.question.create') &&
            selectedText &&
            selectionActions.length &&
            !content.readonly &&
            !asking
          "
          class="selection-popover"
          role="toolbar"
        >
          <AppButton
            v-for="action in selectionActions"
            :key="action.id"
            type="button"
            @click="runAction(action)"
            @mousedown.prevent
          >
            {{ action.title }}
          </AppButton>
        </div>
      </section>
      <Teleport
        v-if="
          appStore.can('ask.question.read') &&
          appStore.can('ask.question.create') &&
          asking &&
          isActive &&
          editorTarget
        "
        :to="editorTarget"
      >
        <form class="ask-editor" @submit.prevent="submitAsk">
          <blockquote>{{ selectedText }}</blockquote>
          <AppFormField id="reader-question" label="问题"
            ><textarea id="reader-question" v-model="question" required /></AppFormField
          >
          <div class="ask-actions">
            <AppButton
              variant="primary"
              type="submit"
              :busy="submitting"
              :disabled="!question.trim()"
            >
              提交问题
            </AppButton>
            <AppButton :disabled="submitting" @click="asking = false">取消</AppButton>
          </div>
        </form>
      </Teleport>
    </template>
    <p v-else-if="!loadingDocuments">暂无可读文档．请选择课次并生成笔记．</p>
  </main>
</template>

<style scoped>
.reader-page {
  min-width: 0;
  padding: 1rem;
}
header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 1rem;
}
.document-select {
  max-width: 60%;
}

.document {
  position: relative;
}
.selection-popover {
  position: sticky;
  bottom: 0.5rem;
  display: flex;
  justify-content: flex-end;
  gap: 0.4rem;
  padding: 0.5rem;
  border-radius: 0.5rem;
  background: var(--surface);
  box-shadow: 0 2px 12px #0002;
}
.reader-page {
  max-width: 58rem;
  margin-inline: auto;
  color: var(--fg);
}
.fullscreen-btn {
  margin-left: auto;
}
.reader-page.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 1000;
  max-width: none;
  width: 100vw;
  height: 100dvh;
  overflow: auto;
  background: var(--surface);
  padding: 1.25rem clamp(1.25rem, 6vw, 5rem);
}
.reader-page.is-fullscreen > header,
.reader-page.is-fullscreen > .document {
  max-width: 72rem;
  margin-inline: auto;
}
.reader-page.is-fullscreen > header {
  position: sticky;
  top: 0;
  z-index: 10;
  padding-block: 0.5rem;
  background: var(--surface);
  border-bottom: 1px solid var(--border-subtle);
}
.ask-editor {
  display: grid;
  gap: 0.75rem;
  margin-block: 1rem;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--surface);
}
.ask-editor .app-form-field {
  margin: 0;
  max-width: none;
}
.ask-actions {
  display: flex;
  gap: 0.5rem;
}
textarea {
  min-height: 5rem;
  width: 100%;
}
[role="alert"] {
  color: var(--error);
}
.visual-only-chip {
  padding: 0.25rem 0.55rem;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 500;
  white-space: nowrap;
  background: color-mix(in srgb, var(--accent, #2563eb) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--accent, #2563eb) 35%, var(--border));
}
</style>
