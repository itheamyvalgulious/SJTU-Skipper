<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { commands } from "../core/pluginRegistry";
import { appStore } from "../stores/app";

const query = ref("");
const selected = ref(0);
const searchInput = ref<HTMLInputElement | null>(null);
const dialog = ref<HTMLDialogElement | null>(null);
const filtered = computed(() => {
  const search = query.value.toLowerCase();
  return commands.filter((command) =>
    `${command.id} ${command.title} ${command.description}`.toLowerCase().includes(search),
  );
});
watch(
  () => appStore.state.paletteOpen,
  async (open) => {
    if (open) {
      query.value = "";
      selected.value = 0;
      await nextTick();
      dialog.value?.showModal();
      searchInput.value?.focus();
    } else dialog.value?.close();
  },
);
watch(query, () => {
  selected.value = 0;
});
async function run(action: (typeof commands)[number]): Promise<void> {
  appStore.state.paletteOpen = false;
  try {
    if (commands.includes(action) && action.permissions.every(appStore.can)) await action.run();
  } catch (error) {
    appStore.toast(error instanceof Error ? error.message : String(error), "error");
  }
}
function keydown(event: KeyboardEvent): void {
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const count = filtered.value.length;
    selected.value = count
      ? (selected.value + (event.key === "ArrowDown" ? 1 : count - 1)) % count
      : 0;
  } else if (event.key === "Enter") {
    const action = filtered.value[selected.value];
    if (action) {
      event.preventDefault();
      void run(action);
    }
  }
}
</script>

<template>
  <dialog
    v-if="appStore.state.paletteOpen"
    ref="dialog"
    class="overlay"
    aria-label="命令面板"
    @click.self="appStore.state.paletteOpen = false"
    @keydown.esc="appStore.state.paletteOpen = false"
    @cancel.prevent="appStore.state.paletteOpen = false"
  >
    <section class="palette">
      <input
        ref="searchInput"
        v-model="query"
        aria-label="搜索命令"
        placeholder="搜索命令"
        @keydown="keydown"
      >
      <button
        v-for="(item, index) in filtered"
        :key="item.id"
        type="button"
        :class="{ selected: index === selected }"
        @click="run(item)"
      >
        <component :is="item.icon" :size="18" aria-hidden="true" />
        <span class="command-text"
          ><strong>{{ item.title }}</strong><small>{{ item.description }}</small></span
        >
      </button>
      <p v-if="!filtered.length">没有匹配的命令．请更换搜索词．</p>
    </section>
  </dialog>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  width: 100vw;
  height: 100vh;
  max-width: none;
  max-height: none;
  margin: 0;
  border: 0;
  z-index: 20;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding-top: 12vh;
  background: transparent;
}
.overlay::backdrop {
  background: rgb(0 0 0 / 45%);
}
.palette {
  display: flex;
  width: min(620px, 90vw);
  max-height: 70vh;
  flex-direction: column;
  overflow: auto;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  box-shadow: 0 12px 36px var(--shadow);
}
input,
button {
  padding: 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--fg);
  text-align: left;
}
input {
  border-bottom: 1px solid var(--border);
  outline: none;
}
button {
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
}
.command-text {
  display: grid;
  gap: 4px;
}
button > svg {
  flex-shrink: 0;
}
button:hover,
button.selected {
  background: var(--accent-soft);
}
small,
p {
  color: var(--muted);
}
</style>
