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

interface AdminPlatformLlm {
  provider_id: string;
  base_url: string;
  api: string;
  api_key: string;
  models: JsonObject;
  roles: Record<string, string>;
}

import { appStore } from "../../stores/app";

const settings = appStore.can("admin.settings.read");
const llm = appStore.state.plugins.includes("llm") && appStore.can("admin.llm.read");
const loaded = ref(false);
const writable = computed(() =>
  appStore.can(activeGroupName.value === "LLM" ? "admin.llm.write" : "admin.settings.write"),
);
const error = ref("");
const notice = ref("");

// Server settings state
const schema = shallowRef<SettingsGroup[]>([]);
const values = reactive<JsonObject>({});
const settingsBusy = ref(false);
const props = defineProps<{ active: string | undefined }>();
const emit = defineEmits<{ groups: [names: string[]] }>();

// Platform LLM state
const llmProviderId = ref("platform");
const llmBaseUrl = ref("");
const llmApi = ref("openai-completions");
const llmApiKey = ref("");
const llmModelsJson = ref("{}");
const llmRolesJson = ref("{}");
const llmBusy = ref(false);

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
    await Promise.all([
      settings &&
        requestJson<SettingsResponse>("GET", "/api/admin/settings").then(applyServerSettings),
      llm && requestJson<AdminPlatformLlm>("GET", "/api/admin/platform-llm").then(applyPlatformLlm),
    ]);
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

function applyPlatformLlm(config: AdminPlatformLlm): void {
  llmProviderId.value = config.provider_id;
  llmBaseUrl.value = config.base_url;
  llmApi.value = config.api;
  llmApiKey.value = config.api_key;
  llmModelsJson.value = JSON.stringify(config.models, null, 2);
  llmRolesJson.value = JSON.stringify(config.roles, null, 2);
}

async function savePlatformLlm(): Promise<void> {
  llmBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const models = JSON.parse(llmModelsJson.value) as JsonObject;
    const roles = JSON.parse(llmRolesJson.value) as Record<string, string>;
    const body = {
      api_key: llmApiKey.value.trim(),
      provider_id: llmProviderId.value.trim() || "platform",
      base_url: llmBaseUrl.value.trim(),
      api: llmApi.value.trim() || "openai-completions",
      models,
      roles,
    };
    const res = await requestJson<AdminPlatformLlm>("PUT", "/api/admin/platform-llm", body);
    applyPlatformLlm(res);
    notice.value = "平台默认模型配置已更新并同步至运行时．";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    llmBusy.value = false;
  }
}
</script>
<template>
  <section>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <div v-if="loaded && activeGroup">
      <div v-if="writable && activeGroup" class="panel-actions">
        <AppButton
          type="button"
          variant="primary"
          :icon="Save"
          :busy="settingsBusy || llmBusy"
          @click="activeGroupName === 'LLM' ? savePlatformLlm() : saveServerSettings()"
        >
          保存{{ activeGroupName === "LLM" ? "LLM 配置" : "服务端配置" }}
        </AppButton>
      </div>
      <fieldset :disabled="!writable || settingsBusy || llmBusy">
        <AppPanel v-if="activeGroupName === 'LLM'" title="LLM">
          <div class="form-grid">
            <AppFormField id="platform-llm-pid" label="Provider ID">
              <input id="platform-llm-pid" v-model="llmProviderId" type="text">
            </AppFormField>
            <AppFormField id="platform-llm-url" label="Base URL">
              <input id="platform-llm-url" v-model="llmBaseUrl" type="url">
            </AppFormField>
            <AppFormField id="platform-llm-api" label="API 协议">
              <input id="platform-llm-api" v-model="llmApi" type="text">
            </AppFormField>
            <AppFormField id="platform-llm-key" label="平台 API Key">
              <input id="platform-llm-key" v-model="llmApiKey" type="text" spellcheck="false">
            </AppFormField>
            <AppFormField id="platform-llm-models" label="模型定义 JSON（models）">
              <textarea id="platform-llm-models" v-model="llmModelsJson" class="mono-area" />
            </AppFormField>
            <AppFormField id="platform-llm-roles" label="默认角色路由 JSON（roles）">
              <textarea id="platform-llm-roles" v-model="llmRolesJson" class="mono-area" />
            </AppFormField>
          </div>
        </AppPanel>
        <AppPanel v-else-if="activeGroup" :key="activeGroup.name" :title="activeGroup.name">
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
.form-grid {
  display: grid;
  gap: 14px;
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
.mono-area {
  min-height: 180px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.82rem;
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
