<script setup lang="ts">
import { computed } from "vue";
import type { SettingDefinition, SettingsGroup, JsonObject, JsonPrimitive } from "../api/schemas";
import AppFormField from "./AppFormField.vue";
import AppSelect from "./AppSelect.vue";
import AppPanel from "./AppPanel.vue";
const props = defineProps<{
  group: SettingsGroup;
  values: JsonObject;
  prefix: string;
  busy: boolean;
  canEdit: (key: string) => boolean;
}>();
const sections = computed(() => {
  const sections = new Map<string, SettingDefinition[]>();
  for (const item of props.group.items) {
    const items = sections.get(item.section);
    if (items) items.push(item);
    else sections.set(item.section, [item]);
  }
  return Array.from(sections, ([name, items]) => ({ name, items }));
});
function locked(item: SettingDefinition) {
  return props.busy || item.readonly || !props.canEdit(item.key);
}
</script>
<template
  ><AppPanel :title="group.name">
    <section
      v-for="section in sections"
      :key="section.name"
      class="settings-section"
      :data-settings-section="section.name"
    >
      <h3 v-if="section.name">{{ section.name }}</h3>
      <AppFormField
        v-for="item in section.items"
        :key="item.key"
        :id="`${prefix}-${item.key}`"
        :label="item.label"
        :description="item.description"
        :checkbox="item.type === 'bool'"
        :compact="item.type === 'int' || item.type === 'float'"
      >
        <input
          v-if="item.type === 'bool'"
          v-model="values[item.key]"
          :id="`${prefix}-${item.key}`"
          type="checkbox"
          :aria-describedby="item.description ? `${prefix}-${item.key}-hint` : undefined"
          :disabled="locked(item)"
        >
        <AppSelect
          v-else-if="item.type === 'select'"
          :id="`${prefix}-${item.key}`"
          :aria-describedby="item.description ? `${prefix}-${item.key}-hint` : undefined"
          :model-value="values[item.key] as JsonPrimitive"
          @update:model-value="values[item.key] = $event"
          :options="item.options"
          :disabled="locked(item)"
          :aria-label="item.label"
        />
        <textarea
          v-else-if="item.type === 'text' || item.type === 'json'"
          :id="`${prefix}-${item.key}`"
          :aria-describedby="item.description ? `${prefix}-${item.key}-hint` : undefined"
          :value="String(values[item.key] ?? '')"
          @input="values[item.key] = ($event.target as HTMLTextAreaElement).value"
          :placeholder="item.placeholder"
          :readonly="locked(item)"
        />
        <input
          v-else
          v-model="values[item.key]"
          :id="`${prefix}-${item.key}`"
          :aria-describedby="item.description ? `${prefix}-${item.key}-hint` : undefined"
          :type="item.type === 'int' || item.type === 'float' ? 'number' : 'text'"
          :step="item.type === 'float' ? 'any' : undefined"
          :placeholder="item.placeholder"
          :readonly="locked(item)"
        >
        <template #status>
          <small
            v-if="item.nullable && (values[item.key] === null || values[item.key] === undefined)"
            class="nullable"
            >未设置</small
          >
        </template>
      </AppFormField>
    </section>
  </AppPanel>
</template>
<style scoped>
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
</style>
