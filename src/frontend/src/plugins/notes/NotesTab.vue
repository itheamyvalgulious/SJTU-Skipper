<script setup lang="ts">
import { FilePenLine, FileText, Files, Logs, RefreshCw, Trash2 } from "@lucide/vue";
import { computed, ref, shallowRef, watch } from "vue";
import type {
  ClassDocumentsResponse,
  DocEntry,
  NoteGenerateRequest,
  JsonPrimitive,
  PipelineNodeStatus,
  SettingDefinition,
  SettingsResponse,
} from "../../api/schemas";
import AppPanel from "../../components/AppPanel.vue";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";
import { useViewUpdates } from "../../core/viewUpdates";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import AgentLogButton from "../../components/AgentLogButton.vue";
import AppDropdown from "../../components/AppDropdown.vue";
import AppSplitButton from "../../components/AppSplitButton.vue";
import NotePipelineStepper from "../../components/NotePipelineStepper.vue";

import { documentTitle, groupDocuments } from "../reader/documents";
type Doc = DocEntry;
const classId = computed(() => appStore.state.selectedClassId);
const logSteps = computed(() =>
  appStore.state.schedulerState.phases
    .filter((phase) => phase.class_id === classId.value)
    .flatMap((phase) =>
      phase.groups.flatMap((group) =>
        group.steps
          .filter(
            (step) =>
              step.state === "running" &&
              ((phase.phase === "note" && ["draft", "edit"].includes(step.id)) ||
                (phase.phase === "prepare" &&
                  (step.id.startsWith("chunk_note_") || step.id === "live_notes"))),
          )
          .map((step) => ({ phase: phase.phase, stepId: step.id })),
      ),
    ),
);
const DEFAULT_PIPELINE_STEPS: readonly { id: string; label: string }[] = [
  { id: "source", label: "原始记录" },
  { id: "outline", label: "四分类大纲" },
  { id: "draft", label: "忠实初稿" },
  { id: "assess", label: "补充评估" },
  { id: "supplement", label: "补充写作" },
  { id: "review", label: "全文审阅" },
  { id: "edit", label: "定点修订" },
];

const notePhase = computed(() =>
  appStore.state.schedulerState.phases.find(
    (phase) => phase.class_id === classId.value && phase.phase === "note",
  ),
);
const docs = ref<Doc[]>([]);
const pipelineNodes = computed<PipelineNodeStatus[]>(() => {
  const live = notePhase.value?.meta?.pipeline ?? [];
  if (live.length) return live;
  if (docs.value.some((doc) => doc.phase === "note")) {
    return DEFAULT_PIPELINE_STEPS.map((step) => ({
      id: step.id,
      label: step.label,
      state: "completed",
    }));
  }
  return [];
});
const visualOnly = ref(false);
const documentGroups = computed(() =>
  groupDocuments(docs.value).map((group) => ({
    ...group,
    doc: group.documents[0],
    title: `打开${group.title}`,
  })),
);
const defaultDocument = computed(() => documentGroups.value[0]);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const instruction = ref("");
const scopeSettings = shallowRef<SettingDefinition[]>([]);
const scopes = ref<Record<string, JsonPrimitive>>({});
const savingScope = ref(false);
async function loadScopes(): Promise<void> {
  const result = await requestJson<SettingsResponse>("GET", "/api/settings");
  scopeSettings.value = result.groups
    .flatMap((group) => group.items)
    .filter((item) => item.key === "notes.generation_mode");
  for (const item of scopeSettings.value)
    scopes.value[item.key] = (result.values[item.key] ?? item.default) as JsonPrimitive;
}
async function setScope(key: string, value: string | number | boolean | null): Promise<void> {
  const previous = scopes.value[key];
  scopes.value[key] = value;
  savingScope.value = true;
  try {
    await requestJson("PUT", "/api/settings", { values: { [key]: value } });
  } catch (cause) {
    scopes.value[key] = previous ?? null;
    appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
  } finally {
    savingScope.value = false;
  }
}
async function refresh(): Promise<void> {
  if (!classId.value) {
    docs.value = [];
    visualOnly.value = false;
    return;
  }
  loading.value = true;
  error.value = "";
  const requestedClassId = classId.value;
  try {
    const result = await requestJson<ClassDocumentsResponse>(
      "GET",
      `/api/reader/documents/${encodeURIComponent(classId.value)}`,
    );
    if (requestedClassId !== classId.value) return;
    docs.value = [...result.published, ...result.chunks, ...result.drafts];
    visualOnly.value = Boolean(result.visual_only);
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
}
function openDoc(doc: Doc): void {
  const directory = doc.path.slice(0, doc.path.lastIndexOf("/") + 1);
  appStore.openPage({
    id: `reader:${classId.value}:${doc.source_kind}:${doc.phase}:${directory}`,
    title: documentTitle(doc),
    kind: "reader",
    props: { classId: classId.value, activeKey: doc.key },
  });
}
function openStepOutput(node: PipelineNodeStatus): void {
  if (!classId.value) return;
  appStore.openPage({
    id: `note-step:${classId.value}:${node.id}`,
    title: `${node.label}（步骤产出）`,
    kind: "note-step",
    props: { classId: classId.value, stepId: node.id },
  });
}
async function generate(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/notes/${encodeURIComponent(classId.value)}/generate`, {
      instruction: instruction.value.trim() || null,
    } satisfies NoteGenerateRequest);
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function deleteNotes(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/note/output`,
    );
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
const { schedule } = useViewUpdates(
  async () => {
    if (!scopeSettings.value.length) {
      try {
        await loadScopes();
      } catch (cause) {
        error.value = cause instanceof Error ? cause.message : String(cause);
      }
    }
    await refresh();
  },
  (event) =>
    (event.type === "reader.updated" || event.type === "scheduler.updated") &&
    (!event.payload.class_id || event.payload.class_id === classId.value),
);
watch(classId, schedule, { immediate: true });
</script>

<template>
  <AppPanel class="notes-tab" title="笔记">
    <template #actions>
      <AppButton
        :icon="RefreshCw"
        variant="text"
        type="button"
        :disabled="loading"
        @click="refresh"
        icon-only
        aria-label="刷新笔记"
        title="刷新笔记"
      />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!classId">请先选择课次．</p>
    <template v-else>
      <p v-if="visualOnly || notePhase?.meta?.visual_only" class="visual-only-badge" data-testid="visual-only-badge">仅画面（STT 额度不足/未启用）</p>
      <NotePipelineStepper
        v-if="pipelineNodes.length"
        :nodes="pipelineNodes"
        @select-step="openStepOutput"
      />
      <div v-if="scopeSettings.length" class="scope-settings">
        <label v-for="item in scopeSettings" :key="item.key" :for="`notes-scope-${item.key}`">
          {{ item.label }}
          <AppSelect
            :id="`notes-scope-${item.key}`"
            :model-value="scopes[item.key] ?? null"
            @update:model-value="setScope(item.key, $event)"
            :disabled="savingScope"
            :options="item.options"
            :aria-label="item.label"
          />
        </label>
      </div>
      <div class="actions">
        <AppButton
          :icon="FilePenLine"
          variant="primary"
          type="button"
          :disabled="busy || savingScope"
          @click="generate"
          >{{
            docs.some((doc) => doc.source_kind === "published") ? "重新生成笔记" : "生成笔记"
          }}</AppButton
        >
        <AppButton
          :icon="Trash2"
          variant="danger"
          type="button"
          :disabled="busy || !docs.length"
          @click="deleteNotes"
        >
          删除笔记输出
        </AppButton>
      </div>
      <label class="instruction"
        >生成说明<textarea v-model="instruction" rows="3" placeholder="可选的生成要求" /></label
      >
      <AppDropdown title="查看 Agent 日志" :icon="Logs" :disabled="!logSteps.length">
        <AgentLogButton
          v-for="step in logSteps"
          :key="`${step.phase}:${step.stepId}`"
          :class-id="classId"
          :phase="step.phase"
          :step-id="step.stepId"
        >
          {{ step.phase === "note" ? "完整笔记（write）" : `分段笔记（${step.stepId}）` }}
        </AgentLogButton>
      </AppDropdown>
      <AppSplitButton
        menu-label="选择笔记"
        :title="defaultDocument?.title ?? '打开笔记'"
        :icon="
          defaultDocument?.chunk
            ? Files
            : defaultDocument?.doc.source_kind === 'draft'
              ? FilePenLine
              : FileText
        "
        :disabled="!documentGroups.length"
        @click="defaultDocument && openDoc(defaultDocument.doc)"
      >
        <AppButton
          v-for="group in documentGroups"
          :key="group.doc.key"
          :icon="group.chunk ? Files : group.doc.source_kind === 'draft' ? FilePenLine : FileText"
          type="button"
          @click="openDoc(group.doc)"
        >
          {{ group.title }}
        </AppButton>
      </AppSplitButton>
    </template>
  </AppPanel>
</template>

<style scoped>
.scope-settings,
.scope-settings label {
  display: grid;
  gap: 0.4rem;
}
.scope-settings {
  margin-block: 0.6rem;
}
.actions {
  display: grid;
  gap: 0.4rem;
  margin: 0.5rem 0;
}
.instruction {
  display: grid;
  gap: 0.35rem;
  margin: 0.6rem 0;
}
textarea {
  width: 100%;
  resize: vertical;
  padding: 0.45rem;
}
.visual-only-badge {
  margin: 0.35rem 0 0.55rem;
  padding: 0.3rem 0.55rem;
  border-radius: 0.35rem;
  font-size: 0.8rem;
  font-weight: 500;
  background: color-mix(in srgb, var(--accent, #2563eb) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--accent, #2563eb) 35%, var(--border));
}
</style>
