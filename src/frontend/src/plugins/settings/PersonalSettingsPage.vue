<script setup lang="ts">
import { Save } from "@lucide/vue";
import { computed, reactive, ref, shallowRef } from "vue";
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
const activeGroupSections = computed(() => {
  const sections = new Map<string, SettingDefinition[]>();
  for (const item of activeGroup.value?.items ?? []) {
    const items = sections.get(item.section);
    if (items) items.push(item);
    else sections.set(item.section, [item]);
  }
  return Array.from(sections, ([name, items]) => ({ name, items }));
});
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
function hasValue(value: JsonValue | undefined): boolean {
  return value !== null && value !== undefined;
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
async function setPersonal(enabled: boolean): Promise<void> {
  if (
    !loaded.value ||
    busy.value ||
    personal.value?.readonly ||
    !canEdit(personalKey) ||
    !appStore.can("settings.personal.read") ||
    !appStore.can("llm.catalog.read")
  )
    return;
  busy.value = true;
  error.value = "";
  try {
    const response = await requestJson<SettingsResponse>("PUT", "/api/settings", {
      values: { [personalKey]: enabled },
    });
    values[personalKey] = response.values[personalKey] === true;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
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
  <main v-if="appStore.can('settings.personal.read')" class="personal-settings-page">
    <header>
      <h1>个人设置</h1>
      <AppButton
        v-if="appStore.can('settings.personal.write')"
        :icon="Save"
        variant="primary"
        type="button"
        :disabled="busy || !loaded"
        @click="save"
        >保存设置</AppButton
      >
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <SettingsLayout v-model="selectedCategory" :categories="categories">
      <AppPanel v-if="activeGroup" :key="activeGroup.name" class="group" :title="activeGroup.name">
        <section
          v-for="section in activeGroupSections"
          :key="section.name"
          class="settings-section"
          :data-settings-section="section.name"
        >
          <h3 v-if="section.name">{{ section.name }}</h3>
          <AppFormField
            v-for="item in section.items"
            :key="item.key"
            :id="`setting-${item.key}`"
            :label="item.label"
            :description="item.description"
            :checkbox="item.type === 'bool'"
            :compact="item.type === 'int' || item.type === 'float'"
          >
            <input
              v-if="item.type === 'bool'"
              v-model="values[item.key]"
              :id="`setting-${item.key}`"
              type="checkbox"
              :aria-describedby="item.description ? `setting-${item.key}-hint` : undefined"
              :disabled="busy || item.readonly || !canEdit(item.key)"
            >
            <AppSelect
              v-else-if="item.type === 'select'"
              :id="`setting-${item.key}`"
              :aria-describedby="item.description ? `setting-${item.key}-hint` : undefined"
              :model-value="values[item.key] as JsonPrimitive"
              @update:model-value="values[item.key] = $event"
              :options="item.options"
              :disabled="busy || item.readonly || !canEdit(item.key)"
              :aria-label="item.label"
            />
            <textarea
              v-else-if="item.type === 'text' || item.type === 'json'"
              :id="`setting-${item.key}`"
              :aria-describedby="item.description ? `setting-${item.key}-hint` : undefined"
              :value="String(values[item.key] ?? '')"
              @input="values[item.key] = ($event.target as HTMLTextAreaElement).value"
              :placeholder="item.placeholder"
              :readonly="busy || item.readonly || !canEdit(item.key)"
            />
            <input
              v-else
              v-model="values[item.key]"
              :id="`setting-${item.key}`"
              :aria-describedby="item.description ? `setting-${item.key}-hint` : undefined"
              :type="item.type === 'int' || item.type === 'float' ? 'number' : 'text'"
              :step="item.type === 'float' ? 'any' : undefined"
              :placeholder="item.placeholder"
              :readonly="busy || item.readonly || !canEdit(item.key)"
            >
            <template #status>
              <small v-if="item.nullable && !hasValue(values[item.key])" class="nullable"
                >未设置</small
              >
            </template>
          </AppFormField>
        </section>
      </AppPanel>
      <KeepAlive>
        <component
          v-if="activeSection"
          :is="activeSection.component"
          :key="activeSection.id"
          v-bind="
            activeSection.id === 'llm'
              ? {
                  usePersonal: values[personalKey] === true,
                  personalDisabled:
                    !loaded || busy || !!personal?.readonly || !canEdit(personalKey),
                  onSetPersonal: setPersonal,
                }
              : {}
          "
        />
      </KeepAlive>
    </SettingsLayout>
  </main>
</template>

<style scoped>
.settings-page {
  padding: 1.25rem;
  color: var(--fg);
  min-width: 0;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
h1 {
  margin: 0;
  font-size: 1.35rem;
}
.settings-section + .settings-section {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid var(--border-subtle);
}
.settings-section h3 {
  margin: 0 0 16px;
  font-size: 14px;
  font-weight: 600;
}
input:not([type="checkbox"]),
textarea {
  width: 100%;
  padding: 0.5rem;
}
textarea {
  min-height: 5rem;
  resize: vertical;
}
.error {
  color: var(--error);
}
@media (max-width: 640px) {
  .personal-settings-page {
    padding: 12px;
  }
}
</style>
