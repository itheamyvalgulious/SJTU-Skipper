<script setup lang="ts">
import { computed } from "vue";
import { type SidebarSide, tabs } from "../core/pluginRegistry";

const props = defineProps<{ side: SidebarSide; activeId: string }>();
const emit = defineEmits<{ select: [id: string] }>();
const visibleTabs = computed(() => tabs.filter((tab) => tab.side === props.side));
</script>

<template>
  <div
    v-if="visibleTabs.length > 1"
    class="sidebar"
    role="tablist"
    :aria-label="side === 'left' ? '课程页签' : '生成页签'"
  >
    <button
      v-for="tab in visibleTabs"
      :key="tab.id"
      type="button"
      role="tab"
      :aria-selected="tab.id === activeId"
      :class="{ active: tab.id === activeId }"
      @click="emit('select', tab.id)"
    >
      {{ tab.title }}
    </button>
  </div>
</template>

<style scoped>
.sidebar {
  display: flex;
  flex-shrink: 0;
  gap: 4px;
  overflow-x: auto;
  padding: 2px 12px 0;
  border-bottom: 1px solid var(--border-subtle);
}
button {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 36px;
  padding: 6px 12px;
  border: 0;
  border-radius: 12px 12px 0 0;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
button:hover {
  background: var(--hover);
  color: var(--fg);
}
button.active {
  background: var(--surface);
  color: var(--accent);
  font-weight: 600;
}
button.active::after {
  position: absolute;
  content: "";
  inset: auto 10px 0;
  height: 2px;
  border-radius: 999px;
  background: var(--accent);
}
</style>
