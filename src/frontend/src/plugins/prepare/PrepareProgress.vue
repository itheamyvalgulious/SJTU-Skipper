<script setup lang="ts">
import { computed } from "vue";
import type { PhaseDetail, ProgressValue, StepDetail } from "../../api/schemas";
import AppProgress from "../../components/AppProgress.vue";
import { formatMediaError } from "../../core/mediaErrors";

const props = defineProps<{ phase: PhaseDetail }>();
const initialization = computed(() => props.phase.meta.initialization);
const stages: Record<string, string> = {
  resolve: "正在解析媒体来源",
  probe: "正在获取媒体时长",
  materialize: "正在建立处理步骤",
};
function measure(steps: StepDetail[], received: number | undefined): ProgressValue {
  let completed = 0,
    total = 0;
  let known = true;
  for (const step of steps) {
    const reported = step.meta.progress;
    const value = reported?.unit === "seconds" ? reported : undefined;
    const span =
      step.meta.start != null && step.meta.end != null
        ? Math.max(0, step.meta.end - step.meta.start)
        : undefined;
    const size =
      received !== undefined
        ? Math.max(received, value?.total ?? 0) || undefined
        : (span ?? value?.total ?? undefined);
    const done = step.state === "completed" && !step.error && !props.phase.meta.cancelled;
    completed +=
      done && size !== undefined ? size : Math.min(size ?? Infinity, value?.completed ?? 0);
    if (size === undefined) known = false;
    else total += size;
  }
  return { completed, ...(known && total > 0 ? { total } : {}), unit: "seconds" };
}
const rows = computed(() => {
  const steps = props.phase.groups.flatMap((group) => group.steps);
  let received: number | undefined;
  if (props.phase.meta.mode === "live") {
    received = 0;
    for (const step of steps) {
      if (step.id === "ingest") received = Math.max(received, step.meta.progress?.completed ?? 0);
    }
  }
  const result: {
    id: string;
    label: string;
    value: ProgressValue;
    summary?: string;
    warning?: boolean;
  }[] = [];
  for (const [id, label, prefix] of [
    ["video", "视频处理进度", "video_"],
    ["audio", "音频处理进度", "audio_"],
    ["stt", "STT 进度", "stt"],
    ["vlm", "VLM 进度", "vlm"],
    ["note", "分段笔记进度", "chunk_note"],
  ] as const) {
    const selected = steps.filter(
      (step) =>
        step.id.startsWith(prefix) ||
        (id === "vlm" && step.id === "live_vlm") ||
        (id === "note" && step.id === "live_notes"),
    );
    const saved = id === "stt" || id === "vlm" ? props.phase.meta.recognition?.[id] : undefined;
    if (!selected.length && !saved) continue;
    const value: ProgressValue = selected.length
      ? measure(selected, received)
      : { completed: 100, total: 100, unit: "percent" };
    if ((id === "stt" || id === "vlm") && received === undefined) {
      const counts = { text: 0, empty: 0, failed: 0, skipped: 0, ...(!selected.length && saved) };
      let done = counts.text + counts.empty + counts.failed + counts.skipped;
      for (const step of selected) {
        if (step.state !== "completed") continue;
        done++;
        if (step.meta.result_status) counts[step.meta.result_status]++;
      }
      const parts = [`已处理 ${done}/${selected.length || done} 段`, `有文字 ${counts.text}`];
      if (counts.empty) parts.push(`无内容 ${counts.empty}`);
      if (counts.failed) parts.push(`失败 ${counts.failed}`);
      if (counts.skipped) parts.push(`跳过 ${counts.skipped}`);
      const unknown = done - counts.text - counts.empty - counts.failed - counts.skipped;
      if (unknown) parts.push(`未统计 ${unknown}`);
      result.push({
        id,
        label: `${id.toUpperCase()} 执行进度`,
        value,
        summary: parts.join(" · "),
        warning: counts.failed > 0,
      });
    } else {
      result.push({ id, label, value });
    }
  }
  const download = props.phase.meta.progress?.download;
  if (download) result.unshift({ id: "download", label: "下载进度", value: download });
  if (result.length) {
    let completed = 100;
    let known = true;
    for (const { value } of result) {
      if (value.total == null || value.total <= 0) {
        known = false;
        completed = 0;
        break;
      }
      completed = Math.min(completed, Math.max(0, value.completed / value.total) * 100);
    }
    result.unshift({
      id: "total",
      label: "总进度",
      value: { completed, ...(known ? { total: 100 } : {}), unit: "percent" },
    });
  }
  return result;
});
function amount(value: number, unit?: string): string {
  if (unit === "bytes") {
    if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GiB`;
    if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MiB`;
    return `${Math.round(value / 1024)} KiB`;
  }
  if (unit === "percent") return `${Math.floor(value)}%`;
  if (unit === "seconds")
    return `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2, "0")}`;
  return String(Math.floor(value));
}
</script>
<template>
  <section class="prepare-progress" aria-label="预处理进度" aria-live="polite">
    <div
      v-if="initialization && initialization.state !== 'completed' && phase.state !== 'completed'"
      class="initialization"
      :data-initialization-state="initialization.state"
    >
      <span>{{ stages[initialization.stage ?? ""] ?? "正在准备处理" }}</span>
      <AppProgress
        :value="initialization.progress?.total ? initialization.progress.completed : undefined"
        :max="initialization.progress?.total ?? 1"
      />
      <small v-if="initialization.progress"
        >{{ amount(initialization.progress.completed, initialization.progress.unit)
        }}<template v-if="initialization.progress.total">
          / {{ amount(initialization.progress.total, initialization.progress.unit) }}</template
        ></small
      >
    </div>
    <p v-if="initialization?.error" role="alert">{{ formatMediaError(initialization.error) }}</p>
    <article v-for="row in rows" :key="row.id" :data-progress-kind="row.id">
      <div>
        <span>{{ row.label }}</span
        ><small
          >{{ amount(row.value.completed, row.value.unit)
          }}<template v-if="row.value.total && row.value.unit !== 'percent'">
            / {{ amount(row.value.total, row.value.unit) }}</template
          >
          <template
            v-if="row.value.total && row.value.unit !== 'percent' && phase.meta.mode !== 'live'"
            >（{{
              Math.min(100, Math.floor((row.value.completed / row.value.total) * 100))
            }}%）</template
          >
        </small>
        <small
          v-if="
            phase.meta.mode === 'live' && row.value.unit === 'seconds' && row.value.total != null
          "
          >落后
          {{ amount(Math.max(0, row.value.total - row.value.completed), row.value.unit) }}</small
        >
      </div>
      <AppProgress
        :value="row.value.total ? row.value.completed : undefined"
        :max="row.value.total ?? 1"
      />
      <small v-if="row.summary" class="summary" :class="{ warning: row.warning }">
        {{ row.summary }}
      </small>
    </article>
  </section>
</template>
<style scoped>
.prepare-progress {
  display: grid;
  gap: 12px;
  margin-block: 16px;
  min-width: 0;
}
article > div {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
}
small {
  color: var(--muted);
}
.prepare-progress :deep(.app-progress) {
  margin-top: 8px;
}
.summary {
  display: block;
  margin-top: 4px;
}
.warning,
[role="alert"] {
  color: var(--error);
  overflow-wrap: anywhere;
}
</style>
