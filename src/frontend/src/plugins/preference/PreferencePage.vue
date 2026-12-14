<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { Check, RefreshCw, Save, Trash2, X } from "@lucide/vue";
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import type {
  PreferenceCreateRequest,
  PreferenceItem,
  PreferenceScope,
  PreferencesResponse,
  PreferenceValue,
} from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import { appStore } from "../../stores/app";

const preferences = ref<PreferencesResponse>({ confirmed: [], pending: [] });
const text = ref("");
const scope = ref<PreferenceScope>("ask");
const busy = ref(false);
const error = ref("");

function scopeLabel(value: PreferenceValue): string {
  return value.scopes.map((item) => (item === "ask" ? "问答" : "笔记")).join("、");
}
async function load(): Promise<void> {
  if (!appStore.can("preference.entry.read")) return;
  preferences.value = await requestJson<PreferencesResponse>("GET", "/api/preferences");
}
async function run(action: () => Promise<void>): Promise<void> {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (cause) {
    error.value = `偏好操作失败：${cause instanceof Error ? cause.message : String(cause)}`;
  } finally {
    busy.value = false;
  }
}
async function add(): Promise<void> {
  if (!appStore.can("preference.entry.write")) return;
  await run(async () => {
    await requestJson("POST", "/api/preferences", {
      text: text.value.trim(),
      scope: scope.value,
    } satisfies PreferenceCreateRequest);
    text.value = "";
    await load();
  });
}
async function remove(item: PreferenceItem): Promise<void> {
  if (!appStore.can("preference.entry.delete")) return;
  await run(async () => {
    await requestJson("DELETE", `/api/preferences/${encodeURIComponent(item.id)}`);
    await load();
  });
}
async function resolve(id: string, accept: boolean): Promise<void> {
  if (!appStore.can("preference.entry.write")) return;
  await run(async () => {
    await requestJson("POST", `/api/preferences/${encodeURIComponent(id)}/resolve`, { accept });
    await load();
  });
}
onMounted(() => void run(load));
</script>
<template>
  <AppPanel v-if="appStore.can('preference.entry.read')" class="preference-page" title="偏好">
    <template #actions>
      <AppButton
        :icon="RefreshCw"
        variant="text"
        type="button"
        :disabled="busy"
        @click="run(load)"
        icon-only
        aria-label="刷新偏好"
        title="刷新偏好"
      />
    </template>
    <form v-if="appStore.can('preference.entry.write')" @submit.prevent="add">
      <AppFormField id="preference-text" label="偏好正文"
        ><textarea id="preference-text" v-model="text" required /></AppFormField
      ><AppFormField id="preference-scope" label="适用范围">
        <AppSelect
          id="preference-scope"
          v-model="scope"
          :options="[
            { value: 'ask', label: '问答' },
            { value: 'notes', label: '笔记' },
          ]"
          aria-label="适用范围"
        />
      </AppFormField>
      <AppButton :icon="Save" variant="primary" type="submit" :disabled="busy || !text.trim()"
        >保存偏好</AppButton
      >
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <section>
      <h3>待确认建议</h3>
      <p v-if="!preferences.pending.length">没有待确认的偏好建议．</p>
      <AppPanel v-for="item in preferences.pending" :key="item.id" class="preference-record">
        <template #header>
          <h4>{{ !item.before ? "新增偏好" : !item.after ? "删除偏好" : "替换偏好" }}</h4>
        </template>
        <template v-if="item.before">
          <h5>原偏好</h5>
          <p>{{ item.before.text }}</p>
          <small>{{ scopeLabel(item.before) }}</small>
        </template>
        <template v-if="item.after">
          <h5>建议偏好</h5>
          <p>{{ item.after.text }}</p>
          <small>{{ scopeLabel(item.after) }}</small>
        </template>
        <AppButton
          v-if="appStore.can('preference.entry.write')"
          :icon="Check"
          variant="primary"
          type="button"
          :disabled="busy"
          @click="resolve(item.id, true)"
          >接受建议</AppButton
        >
        <AppButton
          v-if="appStore.can('preference.entry.write')"
          :icon="X"
          variant="danger"
          type="button"
          :disabled="busy"
          @click="resolve(item.id, false)"
          >拒绝建议</AppButton
        >
      </AppPanel>
    </section>
    <section>
      <h3>已确认偏好</h3>
      <p v-if="!preferences.confirmed.length">还没有偏好．保存偏好后，偏好会显示在这里．</p>
      <AppPanel v-for="item in preferences.confirmed" :key="item.id" class="preference-record">
        <p>{{ item.text }}</p>
        <small>{{ scopeLabel(item) }}</small>
        <AppButton
          v-if="appStore.can('preference.entry.delete')"
          :icon="Trash2"
          variant="danger"
          type="button"
          :disabled="busy"
          @click="remove(item)"
          >删除偏好</AppButton
        >
      </AppPanel>
    </section>
  </AppPanel>
</template>
<style scoped>
.preference-page {
  max-width: 56rem;
  margin-inline: auto;
  padding: 1rem;
}
.preference-page > section {
  margin-top: 24px;
}
h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
}
h4 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}
h5 {
  margin: 12px 0 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--muted);
}
form {
  display: block;
}
textarea {
  min-height: 5rem;
  padding: 0.5rem;
}

.preference-record p {
  white-space: pre-wrap;
}
small {
  color: var(--muted);
  margin-right: 1rem;
}
.preference-record {
  margin-block: 0.75rem;
}
</style>
