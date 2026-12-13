<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { ChevronDown, LoaderCircle, RefreshCw } from "@lucide/vue";
import AppButton from "../../components/AppButton.vue";
import { requestJson } from "../../api/client";
import { appStore, phaseId, phaseKind } from "../../stores/app";
import type { CourseClassNode, CourseNode, CourseTreeResponse, TaskState } from "../../api/schemas";

const nodes = ref<CourseNode[]>([]);
const loading = ref(false);
const initialized = ref(false);
const expanded = ref(new Set<string>());
const pending = new Map<string, Promise<string[]>>();
const loadingCourses = ref(new Set<string>());
const selectedId = computed(() => appStore.state.selectedClassId);
let generation = 0;

function report(errors: string[]): void {
  if (errors.length) appStore.toast([...new Set(errors)].join("\n"), "error");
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
  initialized.value = true;
}
async function loadCourse(course: CourseNode): Promise<string[]> {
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
  if (loading.value) return;
  loading.value = true;
  ++generation;
  pending.clear();
  loadingCourses.value.clear();
  try {
    const result = await requestJson<CourseTreeResponse>(
      force ? "POST" : "GET",
      force ? "/api/input/refresh" : "/api/input/tree",
    );
    applyDirectory(result);
    const errors = await Promise.all(
      nodes.value.filter((course) => expanded.value.has(course.id)).map(loadCourse),
    );
    report([...result.errors, ...errors.flat()]);
  } catch (cause) {
    report([cause instanceof Error ? cause.message : String(cause)]);
  } finally {
    loading.value = false;
  }
}
function select(node: CourseClassNode, course?: CourseNode): void {
  const value = node.action.value;
  const courseId = course?.course_id || value.course;
  appStore.selectClass(value.id, courseId);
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
  void refresh();
}
onMounted(() => {
  window.addEventListener("input:refresh", refreshRequested);
  void refresh(false);
});
onUnmounted(() => window.removeEventListener("input:refresh", refreshRequested));
</script>

<template>
  <section class="courses" aria-label="课程列表" :aria-busy="loading">
    <Teleport to="#left-panel-actions" defer>
      <AppButton
        :icon="RefreshCw"
        icon-only
        variant="text"
        :busy="loading"
        aria-label="刷新课程列表"
        title="刷新课程列表"
        @click="refresh()"
      />
    </Teleport>
    <p v-if="loading && !nodes.length" class="empty">正在加载课程列表…</p>
    <p v-else-if="initialized && !nodes.length" class="empty">暂无课程．</p>
    <div v-for="course in nodes" :key="course.id" class="course">
      <button
        type="button"
        class="course-row"
        :class="{
          selected:
            !expanded.has(course.id) && course.children.some((item) => item.id === selectedId),
        }"
        :aria-expanded="expanded.has(course.id)"
        @click="toggle(course)"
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
        <p v-if="course.loaded && !course.children.length" class="course-empty">暂无课次．</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.courses {
  min-width: 0;
  color: var(--fg);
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
