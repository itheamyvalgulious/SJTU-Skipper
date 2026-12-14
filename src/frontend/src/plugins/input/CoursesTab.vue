<script setup lang="ts">
import { ChevronDown, Link, LoaderCircle, RefreshCw, Trash2, Upload } from "@lucide/vue";
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  onUnmounted,
  ref,
} from "vue";
import { requestJson, uploadMultipart } from "../../api/client";
import type { CourseClassNode, CourseNode, CourseTreeResponse, TaskState } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import { appStore, phaseId, phaseKind } from "../../stores/app";

const nodes = ref<CourseNode[]>([]);
const loading = ref(false);
const initialized = ref(false);
const expanded = ref(new Set<string>());
const pending = new Map<string, Promise<string[]>>();
const loadingCourses = ref(new Set<string>());
const selectedId = computed(() => appStore.state.selectedClassId);
const isEmailMode = computed(() => appStore.state.user?.auth_mode === "email");
const defaultCourse = computed(() => nodes.value.find((course) => course.deletable) ?? null);

const fileInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const urlFormOpen = ref(false);
const remoteUrl = ref("");
const validUrl = computed(
  () => /^https?:\/\//i.test(remoteUrl.value.trim()) && URL.canParse(remoteUrl.value.trim()),
);
const remoteTitle = ref("");
const remoteKind = ref<"recording" | "live">("recording");
const remoteAutoNote = ref(true);
const submittingUrl = ref(false);
const deletingCourse = ref(false);
const contextMenu = ref<{ course: CourseNode; x: number; y: number } | null>(null);

let generation = 0;
let disposed = false;
const selectedTab = ref(true);
onActivated(() => {
  selectedTab.value = true;
});
onDeactivated(() => {
  selectedTab.value = false;
  closeContextMenu();
});
onBeforeUnmount(() => {
  disposed = true;
  ++generation;
});

function report(errors: string[]): void {
  if (!disposed && errors.length) appStore.toast([...new Set(errors)].join("\n"), "error");
}
function applyDirectory(result: CourseTreeResponse): void {
  const known = new Set(result.tree.flatMap((course) => course.children.map((item) => item.id)));
  const saved = result.classes
    .filter((item) => !known.has(item.class_id))
    .map(
      (item): CourseClassNode => ({
        id: item.class_id,
        label: item.title || item.class_id,
        subtitle: "",
        live: false,
        action: {
          action: "input.open_class",
          value: {
            id: item.class_id,
            name: item.title,
            course: item.course_id ?? "",
            kind: "recording",
            label: item.title,
            videos: [],
            live_id: null,
          },
        },
      }),
    );
  nodes.value = [
    ...result.tree,
    ...(saved.length
      ? [{ id: "course:saved", course_id: "", label: "已保存课次", loaded: true, children: saved }]
      : []),
  ];
  if (!initialized.value && saved.some((item) => item.id === selectedId.value))
    expanded.value.add("course:saved");
  if (!initialized.value) {
    for (const course of result.tree) {
      if (course.deletable && (isEmailMode.value || course.children.length > 0)) {
        expanded.value.add(course.id);
      }
    }
  }
  initialized.value = true;
}
async function loadCourse(course: CourseNode): Promise<string[]> {
  if (!appStore.can("input.course.read")) return [];
  if (course.loaded || !course.course_id) return [];
  const existing = pending.get(course.id);
  if (existing) return existing;
  const requestedGeneration = generation;
  loadingCourses.value.add(course.id);
  const request = (async (): Promise<string[]> => {
    try {
      const result = await requestJson<CourseTreeResponse>(
        "GET",
        `/api/input/courses/${encodeURIComponent(course.course_id)}/classes`,
      );
      if (requestedGeneration !== generation) return [];
      const replacement = result.tree.find((item) => item.id === course.id);
      if (replacement) {
        const index = nodes.value.findIndex((item) => item.id === course.id);
        if (index >= 0) nodes.value[index] = replacement;
      }
      return result.errors;
    } catch (cause) {
      return requestedGeneration === generation
        ? [cause instanceof Error ? cause.message : String(cause)]
        : [];
    } finally {
      if (requestedGeneration === generation) {
        loadingCourses.value.delete(course.id);
        pending.delete(course.id);
      }
    }
  })();
  pending.set(course.id, request);
  return request;
}
async function toggle(course: CourseNode): Promise<void> {
  if (course.course_id) appStore.selectCourse(course.course_id);
  if (expanded.value.has(course.id)) {
    expanded.value.delete(course.id);
    return;
  }
  expanded.value.add(course.id);
  report(await loadCourse(course));
}
async function refresh(force = true): Promise<void> {
  if (!appStore.can("input.course.read")) return;
  if (force && !appStore.can("input.course.refresh")) return;
  if (disposed) return;
  loading.value = true;
  const current = ++generation;
  pending.clear();
  loadingCourses.value.clear();
  try {
    const result = await requestJson<CourseTreeResponse>(
      force ? "POST" : "GET",
      force ? "/api/input/refresh" : "/api/input/tree",
    );
    if (current !== generation) return;
    appStore.state.classes = result.classes;
    applyDirectory(result);
    const errors = await Promise.all(
      nodes.value.filter((course) => expanded.value.has(course.id)).map(loadCourse),
    );
    if (current === generation) report([...result.errors, ...errors.flat()]);
  } catch (cause) {
    if (current === generation) report([cause instanceof Error ? cause.message : String(cause)]);
  } finally {
    if (current === generation) loading.value = false;
  }
}
function select(node: CourseClassNode, course?: CourseNode): void {
  const value = node.action.value;
  const courseId = course?.course_id || value.course;
  appStore.selectClass(value.id, courseId);
  if (!appStore.can("input.media.read")) return;
  appStore.openPage({
    id: `class:${value.id}`,
    title: value.name === node.label ? node.label : `${value.name} ${node.label}`.trim(),
    kind: "class-player",
    props: { classId: value.id, courseId },
  });
}
const processingLabels: Record<TaskState, string> = {
  running: "进行中",
  pending: "未开始",
  completed: "已完成",
};
const processingStates = computed(() => {
  const states = new Map<string, TaskState>();
  if (!appStore.can("scheduler.state.read")) return states;
  for (const phase of appStore.state.schedulerState.phases) {
    if (phaseKind(phase) !== "class") continue;
    const classId = phaseId(phase);
    const previous = states.get(classId);
    if (previous === "running") continue;
    if (phase.state === "running" || phase.state === "pending") states.set(classId, phase.state);
    else if (!previous) states.set(classId, "completed");
  }
  return states;
});
function processingLabel(id: string): string {
  const state = processingStates.value.get(id);
  return state ? processingLabels[state] : "";
}
function refreshRequested(): void {
  void refresh(appStore.can("input.course.refresh"));
}
function stemFromName(name: string): string {
  const trimmed = name.trim();
  const dot = trimmed.lastIndexOf(".");
  return dot > 0 ? trimmed.slice(0, dot) : trimmed || "本地视频";
}
function deriveRemoteTitle(urlText: string): string {
  try {
    const parsed = new URL(urlText);
    const tail = parsed.pathname.split("/").filter(Boolean).pop();
    return tail ? decodeURIComponent(tail) : parsed.hostname || "远程视频";
  } catch {
    return "远程视频";
  }
}
function openAddedClass(classId: string, title: string): void {
  const course = defaultCourse.value;
  const courseId = course?.course_id || undefined;
  if (course) {
    expanded.value.add(course.id);
    if (course.course_id) appStore.selectCourse(course.course_id);
  }
  appStore.selectClass(classId, courseId);
  if (!appStore.can("input.media.read")) return;
  appStore.openPage({
    id: `class:${classId}`,
    title,
    kind: "class-player",
    props: { classId, ...(courseId ? { courseId } : {}) },
  });
}
function triggerLocalUpload(): void {
  if (!appStore.can("prepare.run") || !appStore.can("input.recording.upload")) return;
  if (uploading.value) return;
  fileInput.value?.click();
}
async function onFileSelected(event: Event): Promise<void> {
  if (!appStore.can("prepare.run") || !appStore.can("input.recording.upload")) return;
  const target = event.target as HTMLInputElement;
  const file = target.files?.[0];
  target.value = "";
  if (!file || uploading.value) return;
  uploading.value = true;
  const title = stemFromName(file.name);
  try {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("title", title);
    formData.append("auto_note", String(appStore.can("notes.generate")));
    if (defaultCourse.value?.course_id) {
      formData.append("course_id", defaultCourse.value.course_id);
    }
    const result = await uploadMultipart<{ class_id: string }>("/api/input/upload", formData);
    await refresh(false);
    if (disposed) return;
    openAddedClass(result.class_id, title);
    appStore.toast(`已上传并加入默认课程：${title}`);
  } catch (cause) {
    report([cause instanceof Error ? cause.message : String(cause)]);
  } finally {
    uploading.value = false;
  }
}
function toggleUrlForm(): void {
  if (!appStore.can("prepare.run") || !appStore.can("prepare.source.add")) return;
  urlFormOpen.value = !urlFormOpen.value;
}
async function submitRemoteUrl(): Promise<void> {
  if (!appStore.can("prepare.run") || !appStore.can("prepare.source.add")) return;
  const url = remoteUrl.value.trim();
  if (!validUrl.value || submittingUrl.value) return;
  const title = remoteTitle.value.trim() || deriveRemoteTitle(url);
  submittingUrl.value = true;
  try {
    const result = await requestJson<{ class_id: string }>("POST", "/api/prepare/manual", {
      title,
      source: url,
      kind: remoteKind.value,
      auto_note: appStore.can("notes.generate") && remoteAutoNote.value,
      course_id: defaultCourse.value?.course_id ?? "",
    });
    remoteUrl.value = "";
    remoteTitle.value = "";
    urlFormOpen.value = false;
    await refresh(false);
    if (disposed) return;
    openAddedClass(result.class_id, title);
    appStore.toast(`已添加远程视频到默认课程：${title}`);
  } catch (cause) {
    report([cause instanceof Error ? cause.message : String(cause)]);
  } finally {
    submittingUrl.value = false;
  }
}
function closeContextMenu(): void {
  contextMenu.value = null;
}
function onCourseContextMenu(event: MouseEvent, course: CourseNode): void {
  if (!appStore.can("input.course.delete")) return;
  if (!course.deletable) return;
  event.preventDefault();
  event.stopPropagation();
  const x = Math.min(event.clientX, Math.max(8, window.innerWidth - 168));
  const y = Math.min(event.clientY, Math.max(8, window.innerHeight - 56));
  contextMenu.value = { course, x, y };
}
function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") closeContextMenu();
}
async function deleteContextCourse(): Promise<void> {
  if (!appStore.can("input.course.delete")) return;
  const target = contextMenu.value?.course;
  closeContextMenu();
  if (!target?.course_id || deletingCourse.value) return;
  deletingCourse.value = true;
  try {
    const res = await requestJson<{ ok: boolean; deleted_classes?: string[] }>(
      "DELETE",
      `/api/input/courses/${encodeURIComponent(target.course_id)}`,
    );
    if (disposed) return;
    const removedClassIds = new Set([
      ...(res.deleted_classes ?? []),
      ...target.children.map((item) => item.id),
    ]);
    for (const page of [...appStore.state.openPages]) {
      if (page.kind !== "reader" && page.kind !== "class-player") continue;
      if (
        page.props.courseId === target.course_id ||
        (page.props.classId && removedClassIds.has(page.props.classId))
      )
        appStore.closePage(page.id);
    }
    appStore.removeRecentClasses(removedClassIds);
    if (removedClassIds.has(appStore.state.selectedClassId)) {
      appStore.state.selectedClassId = "";
    }
    if (appStore.state.selectedCourseId === target.course_id) {
      appStore.state.selectedCourseId = "";
    }
    expanded.value.delete(target.id);
    await refresh(false);
    if (!disposed) appStore.toast(`已删除课程「${target.label}」`);
  } catch (cause) {
    report([cause instanceof Error ? cause.message : String(cause)]);
  } finally {
    deletingCourse.value = false;
  }
}
onMounted(() => {
  window.addEventListener("input:refresh", refreshRequested);
  window.addEventListener("click", closeContextMenu);
  window.addEventListener("contextmenu", closeContextMenu);
  window.addEventListener("keydown", onWindowKeydown);
  window.addEventListener("scroll", closeContextMenu, true);
  void refresh(false);
});
onUnmounted(() => {
  window.removeEventListener("input:refresh", refreshRequested);
  window.removeEventListener("click", closeContextMenu);
  window.removeEventListener("contextmenu", closeContextMenu);
  window.removeEventListener("keydown", onWindowKeydown);
  window.removeEventListener("scroll", closeContextMenu, true);
});
</script>

<template>
  <section
    v-if="appStore.can('input.course.read')"
    class="courses"
    aria-label="课程列表"
    :aria-busy="loading"
  >
    <Teleport v-if="selectedTab" to="#left-panel-actions" defer>
      <AppButton
        v-if="appStore.can('input.course.refresh')"
        :icon="RefreshCw"
        icon-only
        variant="text"
        :busy="loading"
        aria-label="刷新课程列表"
        title="刷新课程列表"
        @click="refresh()"
      />
    </Teleport>

    <div v-if="isEmailMode" class="email-placeholder" data-testid="email-course-placeholder">
      <p class="email-placeholder-note">请使用 Canvas 登录获取课程表</p>
      <div class="email-quick-actions">
        <AppButton
          v-if="appStore.can('prepare.run') && appStore.can('input.recording.upload')"
          type="button"
          variant="secondary"
          size="sm"
          :icon="Upload"
          :busy="uploading"
          :disabled="uploading"
          data-testid="upload-local-video-btn"
          @click="triggerLocalUpload"
        >
          {{ uploading ? "上传中…" : "本地视频" }}
        </AppButton>
        <AppButton
          v-if="appStore.can('prepare.run') && appStore.can('prepare.source.add')"
          type="button"
          :variant="urlFormOpen ? 'primary' : 'secondary'"
          size="sm"
          :icon="Link"
          data-testid="toggle-remote-url-btn"
          @click="toggleUrlForm"
        >
          远程 URL 视频
        </AppButton>
      </div>

      <input
        v-if="appStore.can('prepare.run') && appStore.can('input.recording.upload')"
        ref="fileInput"
        type="file"
        accept="video/*,audio/*,.mp4,.mkv,.webm,.mov,.avi,.flv,.m4v,.mp3,.wav,.m4a"
        class="sr-only"
        data-testid="local-video-file-input"
        @change="onFileSelected"
      >

      <form
        v-if="appStore.can('prepare.run') && appStore.can('prepare.source.add') && urlFormOpen"
        class="remote-url-form"
        data-testid="remote-url-form"
        @submit.prevent="submitRemoteUrl"
      >
        <input
          v-model="remoteUrl"
          type="url"
          required
          placeholder="https://example.com/lecture.mp4"
          :disabled="submittingUrl"
          aria-label="远程视频 URL"
        >
        <input
          v-model="remoteTitle"
          type="text"
          placeholder="课程名称（可选）"
          :disabled="submittingUrl"
          aria-label="课程名称"
        >
        <div class="remote-form-row">
          <AppSelect
            v-model="remoteKind"
            compact
            :options="[
              { value: 'recording', label: '录播' },
              { value: 'live', label: '直播' },
            ]"
            aria-label="来源类型"
          />
          <label v-if="appStore.can('notes.generate')" class="inline-check">
            <input v-model="remoteAutoNote" type="checkbox" :disabled="submittingUrl">
            <span>自动笔记</span>
          </label>
        </div>
        <div class="remote-form-actions">
          <AppButton
            type="submit"
            variant="primary"
            size="sm"
            :busy="submittingUrl"
            :disabled="!validUrl || submittingUrl"
          >
            {{ submittingUrl ? "添加中…" : "添加到课程" }}
          </AppButton>
          <AppButton
            type="button"
            variant="text"
            size="sm"
            :disabled="submittingUrl"
            @click="urlFormOpen = false"
          >
            取消
          </AppButton>
        </div>
      </form>
    </div>

    <p v-if="loading && !nodes.length" class="empty">正在加载课程列表…</p>
    <p v-else-if="initialized && !nodes.length && !isEmailMode" class="empty">暂无课程．</p>
    <p v-else-if="initialized && !nodes.length && isEmailMode" class="empty">
      默认课程已删除，上传本地视频或添加远程 URL 视频后将自动重新创建．
    </p>

    <div v-for="course in nodes" :key="course.id" class="course">
      <button
        type="button"
        class="course-row"
        :class="{
          selected:
            !expanded.has(course.id) && course.children.some((item) => item.id === selectedId),
        }"
        :aria-expanded="expanded.has(course.id)"
        :title="course.deletable ? '右键可删除默认课程' : undefined"
        :data-course-id="course.course_id"
        @click="toggle(course)"
        @contextmenu="onCourseContextMenu($event, course)"
      >
        <span class="tree-copy"
          ><strong>{{ course.label }}</strong
          ><small v-if="course.subtitle">{{ course.subtitle }}</small></span
        >
        <LoaderCircle
          v-if="loadingCourses.has(course.id)"
          class="loading-icon"
          :size="14"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <ChevronDown
          v-else
          class="tree-caret"
          :class="{ expanded: expanded.has(course.id) }"
          :size="14"
          :stroke-width="1.75"
          aria-hidden="true"
        />
      </button>
      <div v-show="expanded.has(course.id)" class="course-children">
        <button
          v-for="item in course.children"
          :key="item.id"
          type="button"
          class="class-row"
          :aria-current="selectedId === item.id ? 'page' : undefined"
          @click="select(item, course)"
        >
          <span class="tree-copy"
            ><span>{{ item.label }}</span
            ><small v-if="item.subtitle">{{ item.subtitle }}</small></span
          >
          <span v-if="item.live" class="live">直播</span
          ><span v-else-if="processingStates.has(item.id)" class="processing">{{
            processingLabel(item.id)
          }}</span>
        </button>
        <p v-if="course.loaded && !course.children.length" class="course-empty">
          {{ course.deletable ? "暂无视频课次，请点击上方按钮添加．" : "暂无课次．" }}
        </p>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="appStore.can('input.course.delete') && contextMenu"
        class="course-context-menu"
        role="menu"
        :style="{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }"
        data-testid="course-context-menu"
        @click.stop
        @keydown.escape="closeContextMenu"
      >
        <button
          type="button"
          role="menuitem"
          class="danger-item"
          :disabled="deletingCourse"
          data-testid="delete-default-course-btn"
          @click="deleteContextCourse"
        >
          <Trash2 :size="14" aria-hidden="true" />
          <span>{{ deletingCourse ? "正在删除…" : "删除课程" }}</span>
        </button>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.courses {
  min-width: 0;
  color: var(--fg);
}
.email-placeholder {
  display: grid;
  gap: 8px;
  margin: 4px 4px 10px;
  padding: 10px 12px;
  border: 1px dashed var(--border);
  border-radius: 12px;
  background: var(--surface);
}
.email-placeholder-note {
  margin: 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.4;
}
.email-quick-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}
.email-quick-actions :deep(button) {
  justify-content: center;
  width: 100%;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
.remote-url-form {
  display: grid;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--border);
}
.remote-url-form input[type="url"],
.remote-url-form input[type="text"] {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--layer, var(--surface));
  color: var(--fg);
  font-size: 12px;
}
.remote-form-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.inline-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--muted);
  font-size: 12px;
}
.remote-form-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}
.course {
  margin: 0;
}
.course-row,
.class-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 36px;
  margin: 0;
  padding: 7px 12px;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: var(--fg);
  font-size: 13px;
  line-height: 1.4;
  text-align: left;
}
.class-row {
  padding-inline-start: 26px;
  font-weight: 400;
}
.course-row strong {
  font-weight: 600;
}
.course-row:hover,
.class-row:hover {
  background: var(--hover);
  color: var(--fg);
}
.course-row.selected,
.class-row[aria-current="page"] {
  background: var(--accent-soft);
  color: var(--selected-text);
  font-weight: 600;
}
.course-row:focus-visible,
.class-row:focus-visible {
  outline-offset: -2px;
}
.tree-copy {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.tree-copy > span,
.tree-copy > strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tree-copy small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
  font-size: 11px;
  line-height: 15px;
  font-weight: 400;
}
.tree-caret {
  flex-shrink: 0;
  color: var(--muted);
  transition: transform 150ms ease;
}
.tree-caret.expanded {
  transform: rotate(180deg);
}
.processing,
.live {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--accent);
}
.live {
  color: var(--error);
}
.empty,
.course-empty {
  margin: 0;
  padding: 12px;
  color: var(--muted);
  font-size: 12px;
}
.course-empty {
  padding-inline-start: 26px;
}
.loading-icon {
  flex-shrink: 0;
  animation: spin 1s linear infinite;
}
.course-context-menu {
  position: fixed;
  z-index: 9999;
  min-width: 144px;
  padding: 4px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--layer, var(--surface));
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.18);
}
.course-context-menu .danger-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--error);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.course-context-menu .danger-item:hover:not(:disabled) {
  background: var(--hover);
}
.course-context-menu .danger-item:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .loading-icon {
    animation: none;
  }
  .tree-caret {
    transition: none;
  }
}
</style>
