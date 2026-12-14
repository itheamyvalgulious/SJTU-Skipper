<script setup lang="ts">
import AppButton from "./AppButton.vue";
import { Save } from "@lucide/vue";
import { computed } from "vue";

defineEmits<{ save: [] }>();
const props = defineProps<{
  title: string;
  saveable?: boolean;
  busy?: boolean;
  categories: readonly { id: string; title: string }[];
}>();
const selected = defineModel<string>({ default: "" });
const active = computed(
  () => props.categories.find((c) => c.id === selected.value)?.id ?? props.categories[0]?.id,
);
</script>
<template>
  <main class="settings-page">
    <header>
      <h1>{{ title }}</h1>
      <AppButton
        data-settings-save
        v-if="saveable"
        :icon="Save"
        variant="primary"
        :busy="busy"
        @click="$emit('save')"
        >保存设置</AppButton
      >
    </header>
    <slot name="status" />
    <div class="settings-layout">
      <nav class="settings-categories" aria-label="设置类别">
        <button
          v-for="category in categories"
          :key="category.id"
          type="button"
          :data-category="category.id"
          :aria-current="category.id === active ? 'page' : undefined"
          @click="selected = category.id"
        >
          {{ category.title }}
        </button>
      </nav>
      <div class="settings-content">
        <slot :active="active" />
      </div>
    </div>
  </main>
</template>
<style scoped>
.settings-page {
  box-sizing: border-box;
  padding: 1.25rem;
  color: var(--fg);
  min-width: 0;
  height: 100%;
  overflow: auto;
  scrollbar-gutter: stable;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 36px;
}
h1 {
  margin: 0;
  font-size: 1.35rem;
}
.settings-layout {
  display: grid;
  grid-template-columns: 168px minmax(0, 1fr);
  align-items: start;
  gap: 20px;
  margin-top: 20px;
}
.settings-categories {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.settings-categories button {
  min-height: 36px;
  padding: 8px 12px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--muted);
  text-align: left;
}
.settings-categories button:hover {
  background: var(--hover);
  color: var(--fg);
}
.settings-categories button[aria-current="page"] {
  background: var(--accent-soft);
  color: var(--selected-text);
  font-weight: 600;
}
.settings-content {
  min-width: 0;
}
@media (max-width: 640px) {
  .settings-page {
    padding: 12px;
  }
  .settings-layout {
    grid-template-columns: 104px minmax(0, 1fr);
    gap: 12px;
  }
  .settings-categories button {
    padding: 8px;
  }
}
</style>
