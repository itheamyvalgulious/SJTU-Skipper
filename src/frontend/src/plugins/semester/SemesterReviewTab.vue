<script setup lang="ts">
import {
  BookOpenCheck,
  CloudDownload,
  FileUp,
  Play,
  RefreshCw,
  Square,
  Trash2,
} from "@lucide/vue";
import { computed, onMounted, ref, watch } from "vue";
import { requestJson, uploadMultipart } from "../../api/client";
import type {
  CanvasSyncMaterialsResponse,
  CourseMaterialItem,
  CourseTreeResponse,
  SemesterClassSummary,
  SemesterReviewStatusResponse,
} from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import {
  calendarDateFromUnknown,
  compareCalendarDate,
  formatCalendarDate,
  fromInputValue,
  type CalendarDate,
} from "../../core/calendarDate";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore, courseName, phaseId, phaseKind } from "../../stores/app";

const selectedCourseId = ref("");
const beginRead = useLatestRequest(selectedCourseId);
const beginAction = useLatestRequest(selectedCourseId);
const beginUpload = useLatestRequest(selectedCourseId);
const statusCourseName = ref("");
const materials = ref<CourseMaterialItem[]>([]);
const courseClasses = ref<SemesterClassSummary[]>([]);
const canvasSyncAvailable = ref(false);
const autoSyncCanvas = ref(true);
const hasPublished = ref(false);
const instruction = ref("");
const startDate = ref<CalendarDate | null>(null);
const endDate = ref<CalendarDate | null>(null);
const startDateInput = computed<string>({
  get: () => formatCalendarDate(startDate.value),
  set: (value) => {
    startDate.value = fromInputValue(value);
  },
});
const endDateInput = computed<string>({
  get: () => formatCalendarDate(endDate.value),
  set: (value) => {
    endDate.value = fromInputValue(value);
  },
});

function classDate(item: SemesterClassSummary): CalendarDate | null {
  return calendarDateFromUnknown(item.date);
}
const busy = ref(false);
const uploading = ref(false);
const syncingCanvas = ref(false);
const loadingCourses = ref(false);
const error = ref("");
const autoPreparedInfo = ref("");
const syncInfo = ref("");
const fileInput = ref<HTMLInputElement | null>(null);

const courseOptions = computed(() =>
  appStore.state.courses.map((course) => ({
    value: course.course_id,
    label: course.name || course.course_id,
  })),
);
const selectedCourseName = computed(
  () => statusCourseName.value || courseName(selectedCourseId.value),
);

const datedClasses = computed(() =>
  [...courseClasses.value]
    .filter((item) => classDate(item) !== null)
    .sort((left, right) => {
      const a = classDate(left);
      const b = classDate(right);
      return a && b ? compareCalendarDate(a, b) : 0;
    }),
);
const matchedClasses = computed(() => {
  if (!startDate.value && !endDate.value) return courseClasses.value;
  return courseClasses.value.filter((item) => {
    const date = classDate(item);
    if (!date) return false;
    if (startDate.value && compareCalendarDate(date, startDate.value) < 0) return false;
    if (endDate.value && compareCalendarDate(date, endDate.value) > 0) return false;
    return true;
  });
});

const semesterPhase = computed(() =>
  !appStore.can("scheduler.state.read")
    ? undefined
    : appStore.state.schedulerState.phases.find(
        (p) =>
          phaseKind(p) === "course" && phaseId(p) === selectedCourseId.value && p.phase === "semester",
      ),
);
const isRunning = computed(() =>
  Boolean(semesterPhase.value && semesterPhase.value.state !== "completed"),
);

async function loadCourses(force = false): Promise<void> {
  if (!appStore.can("input.course.read")) return;
  if (appStore.state.courses.length && !force) {
    if (!selectedCourseId.value) {
      selectedCourseId.value = appStore.state.courses[0]?.course_id ?? "";
    }
    return;
  }
  loadingCourses.value = true;
  try {
    const result = await requestJson<CourseTreeResponse>("GET", "/api/input/tree");
    appStore.registerCourses(
      result.tree
        .filter((course) => Boolean(course.course_id))
        .map((course) => ({ course_id: course.course_id, name: course.label })),
    );
    if (!selectedCourseId.value && appStore.state.courses.length) {
      selectedCourseId.value = appStore.state.courses[0]?.course_id ?? "";
    }
  } catch (cause) {
    if (!appStore.state.courses.length) {
      error.value = cause instanceof Error ? cause.message : String(cause);
    }
  } finally {
    loadingCourses.value = false;
  }
}

async function refresh(): Promise<void> {
  const current = beginRead();
  if (!appStore.can("semester.review.read")) return;
  const cid = selectedCourseId.value;
  if (!cid) {
    statusCourseName.value = "";
    materials.value = [];
    courseClasses.value = [];
    canvasSyncAvailable.value = false;
    hasPublished.value = false;
    return;
  }
  try {
    const res = await requestJson<SemesterReviewStatusResponse>(
      "GET",
      `/api/courses/${encodeURIComponent(cid)}/semester-review`,
    );
    if (!current() || res.course_id !== cid) return;
    statusCourseName.value = res.course_name ?? "";
    if (res.course_name) {
      appStore.registerCourses([{ course_id: res.course_id, name: res.course_name }]);
    }
    materials.value = appStore.can("semester.material.read") ? (res.materials ?? []) : [];
    courseClasses.value = res.classes ?? [];
    canvasSyncAvailable.value = Boolean(res.canvas_sync_available);
    hasPublished.value = Boolean(res.has_published);
    error.value = "";
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  }
}

async function refreshAll(): Promise<void> {
  await loadCourses(true);
  await refresh();
}

function clearDateRange(): void {
  startDate.value = null;
  endDate.value = null;
}

function selectSecondHalf(): void {
  const items = datedClasses.value;
  if (items.length < 2) return;
  const mid = items[Math.floor(items.length / 2)];
  startDate.value = calendarDateFromUnknown(mid?.date);
  endDate.value = null;
}

async function syncCanvas(): Promise<void> {
  if (!appStore.can("semester.material.upload")) return;
  const cid = selectedCourseId.value;
  if (!cid || syncingCanvas.value) return;
  const current = beginAction();
  syncingCanvas.value = true;
  error.value = "";
  syncInfo.value = "";
  try {
    const res = await requestJson<CanvasSyncMaterialsResponse>(
      "POST",
      `/api/courses/${encodeURIComponent(cid)}/materials/sync-canvas`,
      {},
    );
    if (!current() || cid !== selectedCourseId.value) return;
    materials.value = appStore.can("semester.material.read") ? (res.materials ?? []) : [];
    const failedPart = res.failed ? `，失败 ${res.failed} 份` : "";
    syncInfo.value = `已从 Canvas 导入 ${res.imported} 份课件，跳过 ${res.skipped} 份${failedPart}．`;
    if (res.errors?.length) {
      error.value = res.errors.join("；");
    }
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) syncingCanvas.value = false;
  }
}

async function onUploadChange(ev: Event): Promise<void> {
  if (!appStore.can("semester.material.upload")) return;
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  const cid = selectedCourseId.value;
  if (!file || !cid) return;
  if (uploading.value) return;
  const current = beginUpload();
  input.value = "";
  uploading.value = true;
  error.value = "";
  try {
    const form = new FormData();
    form.append("file", file);
    await uploadMultipart(`/api/courses/${encodeURIComponent(cid)}/materials`, form);
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) uploading.value = false;
  }
}

async function removeMaterial(materialId: string): Promise<void> {
  if (!appStore.can("semester.material.read") || !appStore.can("semester.material.delete")) return;
  const cid = selectedCourseId.value;
  if (busy.value || !cid) return;
  const current = beginAction();
  busy.value = true;
  try {
    await requestJson(
      "DELETE",
      `/api/courses/${encodeURIComponent(cid)}/materials/${encodeURIComponent(materialId)}`,
    );
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}

async function startReview(): Promise<void> {
  if (!appStore.can("semester.review.generate")) return;
  const cid = selectedCourseId.value;
  if (busy.value || !cid) return;
  if (
    startDate.value &&
    endDate.value &&
    compareCalendarDate(startDate.value, endDate.value) > 0
  ) {
    error.value = "开始日期不能晚于结束日期．";
    return;
  }
  const current = beginAction();
  busy.value = true;
  error.value = "";
  autoPreparedInfo.value = "";
  syncInfo.value = "";
  try {
    const res = await requestJson<{
      ok: boolean;
      auto_prepared_classes?: string[];
      canvas_sync?: CanvasSyncMaterialsResponse | null;
    }>("POST", `/api/courses/${encodeURIComponent(cid)}/semester-review`, {
      instruction: instruction.value.trim() || null,
      start_date: startDate.value ? { ...startDate.value } : null,
      end_date: endDate.value ? { ...endDate.value } : null,
      auto_sync_canvas: canvasSyncAvailable.value ? autoSyncCanvas.value : false,
    });
    if (!current()) return;
    if (res.canvas_sync?.available && res.canvas_sync.imported > 0) {
      syncInfo.value = `已自动从 Canvas 同步 ${res.canvas_sync.imported} 份新课件．`;
    }
    if (res.auto_prepared_classes?.length) {
      autoPreparedInfo.value = `系统正在预处理 ${res.auto_prepared_classes.length} 个课次，不会自动生成笔记．预处理完成后，系统会生成学期复习．`;
    }
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}

async function stopReview(): Promise<void> {
  if (!appStore.can("scheduler.state.read") || !appStore.can("scheduler.phase.cancel")) return;
  const cid = selectedCourseId.value;
  if (busy.value || !cid) return;
  const current = beginAction();
  busy.value = true;
  try {
    await requestJson(
      "POST",
      `/api/scheduler/scopes/course/${encodeURIComponent(cid)}/phases/semester/cancel`,
    );
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) busy.value = false;
  }
}

function openReviewDoc(): void {
  if (!appStore.can("reader.document.read")) return;
  if (!selectedCourseId.value) return;
  appStore.openPage({
    id: `reader:course:${selectedCourseId.value}:semester`,
    title: `学期复习（${selectedCourseName.value}）`,
    kind: "reader",
    props: {
      courseId: selectedCourseId.value,
      scopeKind: "course",
      activeKey: "semester:note_semester_review.md",
    },
  });
}

const { invalidate } = useViewUpdates(
  refresh,
  (ev) => ev.type === "scheduler.updated" || ev.type === "reader.updated",
);

onMounted(() => {
  void loadCourses();
});

watch(
  () => appStore.state.courses,
  (courses) => {
    if (!selectedCourseId.value && courses.length) {
      selectedCourseId.value = courses[0]?.course_id ?? "";
    }
  },
);

watch(
  selectedCourseId,
  () => {
    statusCourseName.value = "";
    materials.value = [];
    courseClasses.value = [];
    canvasSyncAvailable.value = false;
    hasPublished.value = false;
    busy.value = false;
    uploading.value = false;
    instruction.value = "";
    startDate.value = null;
    endDate.value = null;
    autoPreparedInfo.value = "";
    syncInfo.value = "";
    error.value = "";
    invalidate();
  },
  { immediate: true },
);
</script>

<template>
  <AppPanel v-if="appStore.can('semester.review.read')" class="semester-tab" title="学期复习">
    <template #actions>
      <AppButton
        :icon="RefreshCw"
        variant="text"
        type="button"
        icon-only
        :busy="loadingCourses"
        aria-label="刷新课程与学期复习状态"
        title="刷新课程与学期复习状态"
        @click="refreshAll"
      />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <div class="course-picker">
      <label class="field-label" for="semester-course-select">选择科目</label>
      <AppSelect
        id="semester-course-select"
        v-model="selectedCourseId"
        :options="courseOptions"
        :disabled="loadingCourses || !courseOptions.length"
        placeholder="请选择科目"
        aria-label="选择科目"
        data-testid="semester-course-select"
      />
    </div>

    <p v-if="!selectedCourseId" class="muted">暂无可选科目，请先刷新或加载课程．</p>
    <template v-else>
      <section class="section-box" aria-label="复习范围选择">
        <header class="box-head">
          <strong>复习范围（按课次日期）</strong>
          <div class="quick-btns">
            <AppButton
              type="button"
              variant="text"
              :disabled="!startDate && !endDate"
              data-testid="semester-range-all-btn"
              @click="clearDateRange"
            >
              全部
            </AppButton>
            <AppButton
              type="button"
              variant="text"
              :disabled="datedClasses.length < 2"
              data-testid="semester-range-second-half-btn"
              @click="selectSecondHalf"
            >
              后半学期
            </AppButton>
          </div>
        </header>
        <div class="date-row">
          <label class="date-field">
            <span>开始</span>
            <input
              v-model="startDateInput"
              type="date"
              aria-label="复习开始日期"
              data-testid="semester-start-date"
            >
          </label>
          <label class="date-field">
            <span>结束</span>
            <input
              v-model="endDateInput"
              type="date"
              aria-label="复习结束日期"
              data-testid="semester-end-date"
            >
          </label>
        </div>
        <p class="muted" data-testid="semester-range-summary">
          <template v-if="courseClasses.length">
            已匹配 {{ matchedClasses.length }} / {{ courseClasses.length }} 节课
          </template>
          <template v-else>暂无已加载课次（可直接同步或上传资料生成复习）．</template>
        </p>
      </section>

      <section class="section-box" aria-label="课程补充资料">
        <header class="box-head">
          <strong>复习资料（.md / .txt / .tex / .pdf / .pptx / .docx）</strong>
          <input
            v-if="appStore.can('semester.material.upload')"
            ref="fileInput"
            type="file"
            accept=".md,.txt,.tex,.pdf,.pptx,.docx"
            class="sr-file"
            data-testid="semester-material-input"
            @change="onUploadChange"
          >
          <div v-if="appStore.can('semester.material.upload')" class="material-actions">
            <AppButton
              v-if="canvasSyncAvailable"
              type="button"
              variant="secondary"
              :icon="CloudDownload"
              :busy="syncingCanvas"
              data-testid="sync-canvas-materials-btn"
              @click="syncCanvas"
            >
              同步 Canvas 课件
            </AppButton>
            <AppButton
              type="button"
              variant="secondary"
              :icon="FileUp"
              :busy="uploading"
              @click="fileInput?.click()"
            >
              上传资料
            </AppButton>
          </div>
        </header>
        <label
          v-if="canvasSyncAvailable && appStore.can('semester.review.generate')"
          class="auto-sync-check"
        >
          <input
            v-model="autoSyncCanvas"
            type="checkbox"
            data-testid="semester-auto-sync-checkbox"
          >
          <span>生成前自动从 Canvas 同步课件</span>
        </label>
        <p v-if="syncInfo" class="info-note">{{ syncInfo }}</p>
        <ul v-if="appStore.can('semester.material.read') && materials.length" class="material-list">
          <li v-for="item in materials" :key="item.id" class="material-row">
            <span class="material-name">
              <span v-if="item.source === 'canvas'" class="source-badge">Canvas</span>
              {{ item.name || item.filename }}
            </span>
            <AppButton
              v-if="appStore.can('semester.material.delete')"
              type="button"
              variant="text"
              :icon="Trash2"
              icon-only
              :aria-label="`删除资料 ${item.name || item.filename}`"
              :disabled="busy"
              @click="removeMaterial(item.id)"
            />
          </li>
        </ul>
        <p v-else-if="appStore.can('semester.material.read')" class="muted">
          暂无复习资料（可直接基于课次笔记/转写或从 Canvas 同步课件）．
        </p>
      </section>

      <AppFormField
        v-if="appStore.can('semester.review.generate')"
        id="review-focus"
        label="复习重点说明"
        ><textarea
          id="review-focus"
          v-model="instruction"
          rows="2"
          placeholder="可选：例如突出期中后定理体系与典型反例"
        />
      </AppFormField>

      <p v-if="autoPreparedInfo" class="info-note">{{ autoPreparedInfo }}</p>
      <p v-if="semesterPhase" class="phase-state" data-testid="semester-phase-status">
        状态：{{
          semesterPhase.meta.cancelled
            ? "已取消"
            : semesterPhase.state === "running"
              ? "生成中…"
              : semesterPhase.state === "completed"
                ? "已完成"
                : "排队中"
        }}
      </p>

      <div class="actions">
        <AppButton
          v-if="appStore.can('semester.review.generate') && !isRunning"
          type="button"
          variant="primary"
          :icon="Play"
          :busy="busy"
          data-testid="start-semester-review-btn"
          @click="startReview"
        >
          {{ hasPublished ? "重新生成学期复习" : "生成学期复习" }}
        </AppButton>
        <AppButton
          v-else-if="
            appStore.can('scheduler.state.read') &&
            appStore.can('scheduler.phase.cancel') &&
            isRunning
          "
          type="button"
          variant="secondary"
          :icon="Square"
          :disabled="busy"
          @click="stopReview"
        >
          取消生成
        </AppButton>
        <AppButton
          v-if="appStore.can('reader.document.read')"
          type="button"
          variant="secondary"
          :icon="BookOpenCheck"
          :disabled="!hasPublished"
          data-testid="open-semester-review-btn"
          @click="openReviewDoc"
        >
          打开学期复习总纲
        </AppButton>
      </div>
    </template>
  </AppPanel>
</template>

<style scoped>
.course-picker {
  display: grid;
  gap: 0.3rem;
  margin-bottom: 0.6rem;
}
.field-label {
  font-size: 0.84rem;
  font-weight: 600;
}
.section-box {
  padding: 0.55rem;
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  margin-bottom: 0.6rem;
}
.box-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  margin-bottom: 0.4rem;
  font-size: 0.84rem;
}
.quick-btns,
.material-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  align-items: center;
}
.date-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.4rem;
  margin-bottom: 0.35rem;
}
.date-field {
  display: grid;
  gap: 0.2rem;
  font-size: 0.78rem;
  color: var(--muted);
}
.date-field input {
  width: 100%;
  min-width: 0;
  padding: 0.25rem 0.35rem;
  border: 1px solid var(--border);
  border-radius: 0.3rem;
  background: var(--surface);
  color: var(--fg);
  font-size: 0.8rem;
}
.auto-sync-check {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.8rem;
  margin: 0.3rem 0 0.4rem;
  cursor: pointer;
}
.sr-file {
  display: none;
}
.material-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.25rem;
}
.material-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.35rem;
  font-size: 0.82rem;
  padding: 0.2rem 0.35rem;
  border-radius: 0.3rem;
  background: color-mix(in srgb, var(--muted, #64748b) 10%, transparent);
}
.material-name {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  min-width: 0;
  overflow-wrap: anywhere;
}
.source-badge {
  flex-shrink: 0;
  font-size: 0.7rem;
  padding: 0.05rem 0.3rem;
  border-radius: 0.25rem;
  background: var(--accent-soft);
  color: var(--selected-text);
}
.muted {
  color: var(--muted);
  font-size: 0.8rem;
  margin: 0;
}

textarea {
  width: 100%;
  resize: vertical;
  padding: 0.4rem;
}
.actions {
  display: grid;
  gap: 0.4rem;
  margin-top: 0.5rem;
}
.info-note,
.phase-state {
  font-size: 0.8rem;
  margin: 0.35rem 0;
}
.error {
  color: var(--error);
  font-size: 0.82rem;
}
</style>
