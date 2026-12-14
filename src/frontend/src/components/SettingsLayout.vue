<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{ categories: readonly { id: string; title: string }[] }>();
const selected = defineModel<string>({ default: "" });
const active = computed(
  () => props.categories.find((c) => c.id === selected.value)?.id ?? props.categories[0]?.id,
);
</script>
<template>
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
</template>
<style scoped>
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
  .settings-layout {
    grid-template-columns: 104px minmax(0, 1fr);
    gap: 12px;
  }
  .settings-categories button {
    padding: 8px;
  }
}
</style>
