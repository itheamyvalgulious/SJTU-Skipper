<script setup lang="ts">
import { Save } from "@lucide/vue";
import { computed, onMounted, reactive, ref, shallowRef } from "vue";
import { requestJson } from "../../api/client";
import type {
  JsonObject,
  JsonPrimitive,
  JsonValue,
  SettingDefinition,
  SettingsGroup,
  SettingsResponse,
} from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";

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

const activeSections = computed(() => {
  const sections = new Map<string, SettingDefinition[]>();
  for (const item of activeGroup.value?.items ?? []) {
    const bucket = sections.get(item.section);
    if (bucket) bucket.push(item);
    else sections.set(item.section, [item]);
  }
  return Array.from(sections, ([name, items]) => ({ name, items }));
});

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
</script>
<template>
  <section>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <LlmSettingsSection v-if="llm && activeGroupName === 'LLM'" system />
    <div v-else-if="loaded && activeGroup">
      <div v-if="writable && activeGroup" class="panel-actions">
        <AppButton
          type="button"
          variant="primary"
          :icon="Save"
          :busy="settingsBusy"
          @click="saveServerSettings"
        >
          保存系统设置
        </AppButton>
      </div>
      <fieldset :disabled="!writable || settingsBusy">
        <AppPanel :key="activeGroup.name" :title="activeGroup.name">
          <section v-for="section in activeSections" :key="section.name" class="settings-section">
            <h3 v-if="section.name">{{ section.name }}</h3>
            <AppFormField
              v-for="item in section.items"
              :key="item.key"
              :id="`admin-setting-${item.key}`"
              :label="item.label"
              :description="item.description"
              :checkbox="item.type === 'bool'"
              :compact="item.type === 'int' || item.type === 'float'"
            >
              <input
                v-if="item.type === 'bool'"
                :id="`admin-setting-${item.key}`"
                :disabled="!!item.readonly"
                v-model="values[item.key]"
                type="checkbox"
              >
              <AppSelect
                v-else-if="item.type === 'select'"
                :id="`admin-setting-${item.key}`"
                :model-value="values[item.key] as JsonPrimitive"
                :disabled="!writable || !!item.readonly"
                :options="item.options"
                :aria-label="item.label"
                @update:model-value="values[item.key] = $event"
              />
              <textarea
                v-else-if="item.type === 'text' || item.type === 'json'"
                :id="`admin-setting-${item.key}`"
                :readonly="!!item.readonly"
                :value="String(values[item.key] ?? '')"
                :placeholder="item.placeholder"
                @input="values[item.key] = ($event.target as HTMLTextAreaElement).value"
              />
              <input
                v-else
                :id="`admin-setting-${item.key}`"
                :disabled="!!item.readonly"
                v-model="values[item.key]"
                :type="item.type === 'int' || item.type === 'float' ? 'number' : 'text'"
                :step="item.type === 'float' ? 'any' : undefined"
                :placeholder="item.placeholder"
              >
            </AppFormField>
          </section>
        </AppPanel>
      </fieldset>
    </div>
  </section>
</template>
<style scoped>
fieldset {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}

.panel-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 12px;
}
.settings-section + .settings-section {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--border-subtle);
}
.settings-section h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
}
input:not([type="checkbox"]),
textarea {
  width: 100%;
  padding: 0.5rem;
}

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
