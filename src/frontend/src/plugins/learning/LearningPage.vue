<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { Pencil, RefreshCw, Save, Search, Trash2 } from "@lucide/vue";
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import { appStore } from "../../stores/app";

interface Assessment {
  id?: number;
  topic: string;
  level: string;
  evidence: string;
  score?: number;
}
const rows = ref<Assessment[]>([]),
  query = ref(""),
  topic = ref(""),
  evidence = ref(""),
  level = ref("unfamiliar"),
  error = ref("");
const busy = ref(false);
const levelLabels: Record<string, string> = {
  unfamiliar: "不了解",
  impression: "能说出用途，细节不清楚",
  understand: "看得懂给出的推导",
  proficient: "能独立运用",
};
async function run(action: () => Promise<void>): Promise<void> {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function rebuild(): Promise<void> {
  if (!appStore.can("learning.index.rebuild")) return;
  await run(async () => {
    await requestJson("POST", "/api/learning/rebuild");
    await search();
  });
}
let searchRequest = 0;
async function search(): Promise<void> {
  if (!appStore.can("learning.record.read")) return;
  const current = ++searchRequest;
  try {
    const result = await requestJson<Assessment[]>(
      "GET",
      `/api/learning?q=${encodeURIComponent(query.value)}`,
    );
    if (current !== searchRequest) return;
    rows.value = result;
    error.value = "";
  } catch (e) {
    if (current !== searchRequest) return;
    error.value = e instanceof Error ? e.message : String(e);
  }
}
async function save(): Promise<void> {
  if (!appStore.can("learning.record.write")) return;
  await run(async () => {
    await requestJson("POST", "/api/learning", {
      topic: topic.value,
      level: level.value,
      evidence: evidence.value,
    });
    topic.value = "";
    evidence.value = "";
    await search();
  });
}
function edit(row: Assessment): void {
  topic.value = row.topic;
  level.value = row.level;
  evidence.value = row.evidence;
}
async function remove(row: Assessment): Promise<void> {
  if (!appStore.can("learning.record.delete")) return;
  await run(async () => {
    if (row.id !== undefined) {
      await requestJson("DELETE", `/api/learning/${row.id}`);
      await search();
    }
  });
}
onMounted(() => {
  void search();
});
</script>
<template>
  <AppPanel v-if="appStore.can('learning.record.read')" class="learning-page" title="学情">
    <form v-if="appStore.can('learning.record.write')" @submit.prevent="save">
      <AppFormField id="learning-topic" label="知识点"
        ><input id="learning-topic" v-model="topic" required></AppFormField
      ><AppFormField id="learning-level" label="掌握程度"
        ><AppSelect
          id="learning-level"
          v-model="level"
          :options="Object.entries(levelLabels).map(([value, label]) => ({ value, label }))"
          aria-label="掌握程度"
        /></AppFormField
      ><AppFormField id="learning-evidence" label="判断依据"
        ><textarea id="learning-evidence" v-model="evidence" required /></AppFormField
      >
      <AppButton :icon="Save" variant="primary" type="submit" :disabled="busy">记录学情</AppButton>
    </form>
    <form class="search" @submit.prevent="search">
      <input v-model="query" aria-label="搜索学情" placeholder="搜索知识点">
      <AppButton :icon="Search" variant="primary" type="submit">搜索</AppButton>
    </form>
    <AppButton
      v-if="appStore.can('learning.index.rebuild')"
      :icon="RefreshCw"
      variant="secondary"
      type="button"
      :disabled="busy"
      @click="rebuild"
      >重建搜索索引</AppButton
    >
    <p v-if="!rows.length && !error">暂无学情记录．添加知识点和掌握程度后，记录会显示在这里．</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <AppPanel v-for="row in rows" :key="row.id ?? row.topic" class="learning-record">
      <strong>{{ row.topic }}</strong><span>{{ levelLabels[row.level] ?? row.level }}</span>
      <p>{{ row.evidence }}</p>
      <AppButton
        v-if="appStore.can('learning.record.write')"
        :icon="Pencil"
        variant="secondary"
        type="button"
        :disabled="busy"
        @click="edit(row)"
        >编辑学情</AppButton
      >
      <AppButton
        v-if="appStore.can('learning.record.delete')"
        :icon="Trash2"
        variant="danger"
        type="button"
        :disabled="busy"
        @click="remove(row)"
        >删除</AppButton
      >
    </AppPanel>
  </AppPanel>
</template>
<style scoped>
.learning-page {
  max-width: 56rem;
  margin-inline: auto;
  padding: 1rem;
}
form.search {
  display: grid;
  gap: 0.5rem;
  margin-bottom: 1rem;
}
input,
textarea {
  padding: 0.5rem;
}
.learning-record span {
  margin-left: 0.75rem;
  color: var(--muted);
}
.learning-record p {
  white-space: pre-wrap;
}
[role="alert"] {
  color: var(--error);
}
</style>
