<script setup lang="ts">
import SettingsGroupPanel from "../../components/SettingsGroupPanel.vue";
import { computed, reactive, ref, shallowRef } from "vue";
import { requestJson } from "../../api/client";
import type {
  JsonObject,
  JsonValue,
  SettingDefinition,
  SettingsGroup,
  SettingsResponse,
} from "../../api/schemas";

import SettingsLayout from "../../components/SettingsLayout.vue";
import { settingsSections } from "../../core/pluginRegistry";
import { useLatestRequest, useViewUpdates } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const schema = shallowRef<SettingsGroup[]>([]);
const values = reactive<JsonObject>({});
const busy = ref(false);
const loaded = ref(false);
const beginRead = useLatestRequest(busy);
const personalKey = "llm.use_personal";
const personal = computed(() =>
  schema.value.flatMap((group) => group.items).find((item) => item.key === personalKey),
);
const error = ref("");
const selectedCategory = ref("");
const groups = computed(() =>
  schema.value
    .map((group) => ({
      name: group.name,
      items: group.items.filter(
        (item) =>
          (item.key !== "notes.chunks_enabled" || appStore.can("notes.generate")) &&
          item.key !== personalKey &&
          !item.hidden &&
          item.type !== "action" &&
          isVisible(item),
      ),
    }))
    .filter((group) => group.items.length > 0),
);
const categories = computed(() =>
  [
    ...groups.value.map((group) => ({ id: `group:${group.name}`, title: group.name })),
    ...settingsSections.map((section) => ({ id: `section:${section.id}`, title: section.title })),
  ].sort((left, right) => (left.title < right.title ? -1 : left.title > right.title ? 1 : 0)),
);
const activeCategory = computed(() =>
  categories.value.some((category) => category.id === selectedCategory.value)
    ? selectedCategory.value
    : categories.value[0]?.id,
);
const activeGroup = computed(() =>
  groups.value.find((group) => `group:${group.name}` === activeCategory.value),
);
const activeSection = computed(() =>
  settingsSections.find((section) => `section:${section.id}` === activeCategory.value),
);

function canEdit(key: string): boolean {
  return (
    appStore.can("settings.personal.write") &&
    (!key.startsWith("llm.") || appStore.can("llm.configuration.write")) &&
    (key !== "notes.chunks_enabled" || appStore.can("notes.generate"))
  );
}
function isVisible(item: SettingDefinition): boolean {
  const condition = item.visible_when;
  if (!condition) return true;
  return condition.values.includes(values[condition.key] ?? null);
}

function applySettings(response: SettingsResponse): void {
  schema.value = response.groups;
  for (const key of Object.keys(values)) delete values[key];
  Object.assign(values, response.values);
  for (const group of response.groups)
    for (const item of group.items) {
      if (!(item.key in values)) values[item.key] = item.default;
      if (item.type === "json") values[item.key] = JSON.stringify(values[item.key], null, 2);
    }
}
async function load(): Promise<void> {
  if (busy.value || !appStore.can("settings.personal.read")) return;
  const current = beginRead();
  try {
    const response = await requestJson<SettingsResponse>("GET", "/api/settings");
    if (!current()) return;
    if (!loaded.value) {
      applySettings(response);
      loaded.value = true;
      error.value = "";
    } else {
      for (const key of ["notes.chunks_enabled", personalKey]) {
        if (key in response.values) values[key] = response.values[key] ?? null;
      }
    }
  } catch (cause) {
    if (current()) error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
const section = ref<{ save: () => void; busy: boolean; saveable: boolean }>();
async function save(): Promise<void> {
  if (!loaded.value || busy.value) return;
  if (!appStore.can("settings.personal.read") || !appStore.can("settings.personal.write")) return;
  busy.value = true;
  error.value = "";
  try {
    const payload: JsonObject = {};
    for (const group of schema.value)
      for (const item of group.items) {
        if (
          item.key === personalKey ||
          item.hidden ||
          item.readonly ||
          item.type === "action" ||
          !canEdit(item.key)
        )
          continue;
        payload[item.key] = values[item.key] ?? null;
        if (item.type === "json")
          payload[item.key] = JSON.parse(payload[item.key] as string) as JsonValue;
        if (item.nullable && payload[item.key] === "") payload[item.key] = null;
      }
    applySettings(await requestJson<SettingsResponse>("PUT", "/api/settings", { values: payload }));
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
useViewUpdates(load, (event) => event.type === "settings.updated");
</script>

<template>
  <SettingsLayout
    v-if="appStore.can('settings.personal.read')"
    title="个人设置"
    v-model="selectedCategory"
    :categories="categories"
    :saveable="section?.saveable ?? (!!activeGroup && appStore.can('settings.personal.write'))"
    :busy="busy || !loaded || !!section?.busy"
    @save="section ? section.save() : save()"
    ><template #status><p v-if="error" class="error" role="alert">{{ error }}</p></template>
    <SettingsGroupPanel
      v-if="activeGroup"
      :key="activeGroup.name"
      :group="activeGroup"
      :values="values"
      prefix="setting"
      :busy="busy"
      :can-edit="canEdit"
    />
    <KeepAlive>
      <component
        ref="section"
        v-if="activeSection"
        :is="activeSection.component"
        :key="activeSection.id"
        v-bind="
          activeSection.id === 'llm'
            ? {
                usePersonal: values[personalKey] === true,
                personalDisabled: !loaded || busy || !!personal?.readonly || !canEdit(personalKey),
                onSetPersonal: (enabled: boolean) => {
                  values[personalKey] = enabled;
                },
              }
            : {}
        "
      />
    </KeepAlive>
  </SettingsLayout>
</template>
<style scoped>
.error {
  color: var(--error);
}
</style>
