<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { BookOpenCheck, FileUp, Play, RefreshCw, Square, Trash2 } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { requestJson, uploadMultipart } from "../../api/client";
import type { CourseMaterialItem, SemesterReviewStatusResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppPanel from "../../components/AppPanel.vue";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore, phaseId, phaseKind } from "../../stores/app";

const courseId = computed(() => appStore.state.selectedCourseId);
const beginRead = useLatestRequest(courseId);
const beginAction = useLatestRequest(courseId);
const beginUpload = useLatestRequest(courseId);
const materials = ref<CourseMaterialItem[]>([]);
const hasPublished = ref(false);
const instruction = ref("");
const busy = ref(false);
const uploading = ref(false);
const error = ref("");
const autoPreparedInfo = ref("");
const fileInput = ref<HTMLInputElement | null>(null);

const semesterPhase = computed(() =>
  !appStore.can("scheduler.state.read")
    ? undefined
    : appStore.state.schedulerState.phases.find(
        (p) => phaseKind(p) === "course" && phaseId(p) === courseId.value && p.phase === "semester",
      ),
);
const isRunning = computed(() =>
  Boolean(semesterPhase.value && semesterPhase.value.state !== "completed"),
);

async function refresh(): Promise<void> {
  const current = beginRead();
  if (!appStore.can("semester.review.read")) return;
  if (!courseId.value) {
    materials.value = [];
    hasPublished.value = false;
    return;
  }
  try {
    const request = courseId.value;
    const res = await requestJson<SemesterReviewStatusResponse>(
      "GET",
      `/api/courses/${encodeURIComponent(courseId.value)}/semester-review`,
    );
    if (!current() || res.course_id !== request) return;
    materials.value = appStore.can("semester.material.read") ? (res.materials ?? []) : [];
    hasPublished.value = Boolean(res.has_published);
    error.value = "";
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  }
}

async function onUploadChange(ev: Event): Promise<void> {
  if (!appStore.can("semester.material.upload")) return;
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !courseId.value) return;
  if (uploading.value) return;
  const current = beginUpload();
  input.value = "";
  uploading.value = true;
  error.value = "";
  try {
    const form = new FormData();
    form.append("file", file);
    await uploadMultipart(`/api/courses/${encodeURIComponent(courseId.value)}/materials`, form);
    if (current()) await refresh();
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    if (current()) uploading.value = false;
  }
}

async function removeMaterial(materialId: string): Promise<void> {
  if (!appStore.can("semester.material.read") || !appStore.can("semester.material.delete")) return;
  if (busy.value || !courseId.value) return;
  const current = beginAction();
  busy.value = true;
  try {
    await requestJson(
      "DELETE",
      `/api/courses/${encodeURIComponent(courseId.value)}/materials/${encodeURIComponent(materialId)}`,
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
  if (busy.value || !courseId.value) return;
  const current = beginAction();
  busy.value = true;
  error.value = "";
  autoPreparedInfo.value = "";
  try {
    const res = await requestJson<{
      ok: boolean;
      auto_prepared_classes?: string[];
    }>("POST", `/api/courses/${encodeURIComponent(courseId.value)}/semester-review`, {
      instruction: instruction.value.trim() || null,
    });
    if (!current()) return;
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
  if (busy.value || !courseId.value) return;
  const current = beginAction();
  busy.value = true;
  try {
    await requestJson(
      "POST",
      `/api/scheduler/scopes/course/${encodeURIComponent(courseId.value)}/phases/semester/cancel`,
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
  if (!courseId.value) return;
  appStore.openPage({
    id: `reader:course:${courseId.value}:semester`,
    title: `学期复习（${courseId.value}）`,
    kind: "reader",
    props: {
      courseId: courseId.value,
      scopeKind: "course",
      activeKey: "published:semester:note_semester_review.md",
    },
  });
}

const { invalidate } = useViewUpdates(
  refresh,
  (ev) => ev.type === "scheduler.updated" || ev.type === "reader.updated",
);
watch(
  courseId,
  () => {
    materials.value = [];
    hasPublished.value = false;
    busy.value = false;
    uploading.value = false;
    instruction.value = "";
    autoPreparedInfo.value = "";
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
        aria-label="刷新学期复习状态"
        title="刷新学期复习状态"
        @click="refresh"
      />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!courseId">请先在课程列表中选择课程．</p>
    <template v-else>
      <p class="course-chip">当前课程：<strong>{{ courseId }}</strong></p>
      <section class="materials-box" aria-label="课程补充资料">
        <header class="box-head">
          <strong>复习资料（.md / .txt / .pdf）</strong>
          <input
            v-if="appStore.can('semester.material.upload')"
            ref="fileInput"
            type="file"
            accept=".md,.txt,.pdf"
            class="sr-file"
            data-testid="semester-material-input"
            @change="onUploadChange"
          >
          <AppButton
            v-if="appStore.can('semester.material.upload')"
            type="button"
            variant="secondary"
            :icon="FileUp"
            :busy="uploading"
            @click="fileInput?.click()"
          >
            上传资料
          </AppButton>
        </header>
        <ul v-if="appStore.can('semester.material.read') && materials.length" class="material-list">
          <li v-for="item in materials" :key="item.id" class="material-row">
            <span>{{ item.name || item.filename }}</span>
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
          暂无上传资料（可直接基于各课次笔记或转写画面汇总）．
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
.course-chip {
  margin: 0.25rem 0 0.55rem;
  font-size: 0.85rem;
}
.materials-box {
  padding: 0.55rem;
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  margin-bottom: 0.6rem;
}
.box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  margin-bottom: 0.4rem;
  font-size: 0.84rem;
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
  font-size: 0.82rem;
  padding: 0.2rem 0.35rem;
  border-radius: 0.3rem;
  background: color-mix(in srgb, var(--muted, #64748b) 10%, transparent);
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
  color: var(--danger);
  font-size: 0.82rem;
}
</style>
