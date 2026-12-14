<script setup lang="ts">
import SettingsGroupPanel from "../../components/SettingsGroupPanel.vue";
import { computed, onMounted, reactive, ref, shallowRef } from "vue";
import { requestJson } from "../../api/client";
import type { JsonObject, JsonValue, SettingsGroup, SettingsResponse } from "../../api/schemas";

import { appStore } from "../../stores/app";
import LlmSettingsSection from "../llm/LlmSettingsSection.vue";

const settings = appStore.can("admin.settings.read");
const llm = appStore.state.plugins.includes("llm") && appStore.can("admin.llm.read");
const loaded = ref(false);
const writable = computed(() => appStore.can("admin.settings.write"));
const error = ref("");
const notice = ref("");

// Server settings state
const schema = shallowRef<SettingsGroup[]>([]);
const values = reactive<JsonObject>({});
const settingsBusy = ref(false);
const props = defineProps<{ active: string | undefined }>();
const emit = defineEmits<{ groups: [names: string[]] }>();

const visibleGroups = computed(() =>
  schema.value
    .map((group) => ({
      name: group.name,
      items: group.items.filter((item) => !item.hidden && item.type !== "action"),
    }))
    .filter((group) => group.items.length > 0)
    .concat(llm ? [{ name: "LLM", items: [] }] : [])
    .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)),
);

const activeGroupName = computed(() =>
  props.active?.startsWith("group:") ? props.active.slice(6) : undefined,
);

const activeGroup = computed(() =>
  visibleGroups.value.find((group) => group.name === activeGroupName.value),
);

function applyServerSettings(response: SettingsResponse): void {
  schema.value = response.groups;
  for (const key of Object.keys(values)) delete values[key];
  Object.assign(values, response.values);
  for (const group of response.groups) {
    for (const item of group.items) {
      if (!(item.key in values)) values[item.key] = item.default;
      if (item.type === "json") {
        values[item.key] = JSON.stringify(values[item.key], null, 2);
      }
    }
  }
}

onMounted(async () => {
  try {
    if (settings)
      applyServerSettings(await requestJson<SettingsResponse>("GET", "/api/admin/settings"));
    loaded.value = true;
    emit(
      "groups",
      visibleGroups.value.map((group) => group.name),
    );
  } catch (cause) {
    error.value = String(cause);
  }
});

async function saveServerSettings(): Promise<void> {
  settingsBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const payload: JsonObject = { ...values };
    for (const group of schema.value) {
      for (const item of group.items) {
        if (item.readonly || item.type === "action") {
          delete payload[item.key];
          continue;
        }
        if (item.type === "json") {
          payload[item.key] = JSON.parse(String(payload[item.key] ?? "null")) as JsonValue;
        }
        if (item.nullable && payload[item.key] === "") {
          payload[item.key] = null;
        }
      }
    }
    const res = await requestJson<SettingsResponse>("PUT", "/api/admin/settings", {
      values: payload,
    });
    applyServerSettings(res);
    notice.value = "服务端配置已保存并即时生效．";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    settingsBusy.value = false;
  }
}
const section = ref<InstanceType<typeof LlmSettingsSection>>();
defineExpose({
  save: () => (section.value ? section.value.save() : saveServerSettings()),
  busy: computed(() => section.value?.busy ?? settingsBusy.value),
  saveable: computed(
    () =>
      section.value?.saveable ??
      (writable.value && !!activeGroup.value && activeGroupName.value !== "LLM"),
  ),
});
</script>
<template>
  <section>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <LlmSettingsSection ref="section" v-if="llm && activeGroupName === 'LLM'" system />
    <div v-else-if="loaded && activeGroup">
      <SettingsGroupPanel
        :key="activeGroup.name"
        :group="activeGroup"
        :values="values"
        prefix="admin-setting"
        :busy="settingsBusy"
        :can-edit="() => writable"
      />
    </div>
  </section>
</template>
<style scoped>
.error {
  color: var(--error);
}
.notice {
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--selected-text);
  font-size: 0.88rem;
}
</style>
