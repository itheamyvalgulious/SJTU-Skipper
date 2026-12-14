<script setup lang="ts">
import { X } from "@lucide/vue";
import { computed, onMounted, onUnmounted, ref } from "vue";
import { appStore } from "../stores/app";

const draggedId = ref("");
const menu = ref<{ pageId: string; x: number; y: number } | null>(null);
let pointerId: number | undefined;
let startX = 0;
let moved = false;

const hasRightTabs = computed(() => {
  if (!menu.value) return false;
  const idx = appStore.state.openPages.findIndex((page) => page.id === menu.value?.pageId);
  return idx >= 0 && idx < appStore.state.openPages.length - 1;
});

function closeMenu(): void {
  menu.value = null;
}

function openMenu(event: MouseEvent, id: string): void {
  event.preventDefault();
  event.stopPropagation();
  const x = Math.min(event.clientX, Math.max(8, window.innerWidth - 156));
  const y = Math.min(event.clientY, Math.max(8, window.innerHeight - 132));
  menu.value = { pageId: id, x, y };
}

function startDrag(event: PointerEvent, id: string): void {
  if (event.button !== 0) return;
  closeMenu();
  pointerId = event.pointerId;
  startX = event.clientX;
  moved = false;
  draggedId.value = id;
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
}

function moveDrag(event: PointerEvent): void {
  if (event.pointerId !== pointerId || (!moved && Math.abs(event.clientX - startX) < 5)) return;
  moved = true;
  const button = event.currentTarget as HTMLElement;
  const tabs = button.closest(".page-tabs");
  const target = document
    .elementFromPoint(event.clientX, event.clientY)
    ?.closest<HTMLElement>(".page-tab");
  if (!target || target.parentElement !== tabs || target.dataset.pageId === draggedId.value) return;
  const pages = appStore.state.openPages;
  const from = pages.findIndex((page) => page.id === draggedId.value);
  const to = pages.findIndex((page) => page.id === target.dataset.pageId);
  if (from < 0 || to < 0) return;
  const rect = target.getBoundingClientRect();
  const insertion = to + (event.clientX >= rect.x + rect.width / 2 ? 1 : 0);
  const destination = insertion - (from < insertion ? 1 : 0);
  if (from === destination) return;
  pages.splice(destination, 0, ...pages.splice(from, 1));
}

function finishDrag(event: PointerEvent): void {
  if (event.pointerId !== pointerId) return;
  pointerId = undefined;
  draggedId.value = "";
  window.setTimeout(() => {
    moved = false;
  }, 0);
}

function selectPage(id: string): void {
  if (!moved && appStore.state.openPages.some((page) => page.id === id))
    appStore.state.activePageId = id;
}

function handleCloseCurrent(): void {
  const id = menu.value?.pageId;
  closeMenu();
  if (id) appStore.closePage(id);
}

function handleCloseRight(): void {
  const id = menu.value?.pageId;
  closeMenu();
  if (id) appStore.closePagesToRight(id);
}

function handleCloseAll(): void {
  closeMenu();
  appStore.closeAllPages();
}

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") closeMenu();
}

function onWindowPointerDown(event: PointerEvent): void {
  const target = event.target as HTMLElement | null;
  if (target?.closest(".page-tab-context-menu")) return;
  closeMenu();
}

onMounted(() => {
  window.addEventListener("pointerdown", onWindowPointerDown, true);
  window.addEventListener("contextmenu", closeMenu);
  window.addEventListener("keydown", onWindowKeydown);
  window.addEventListener("scroll", closeMenu, true);
});

onUnmounted(() => {
  window.removeEventListener("pointerdown", onWindowPointerDown, true);
  window.removeEventListener("contextmenu", closeMenu);
  window.removeEventListener("keydown", onWindowKeydown);
  window.removeEventListener("scroll", closeMenu, true);
});
</script>

<template>
  <div
    v-if="appStore.state.openPages.length"
    class="page-tabs"
    role="tablist"
    aria-label="打开页面"
  >
    <div
      v-for="page in appStore.state.openPages"
      :key="page.id"
      class="page-tab"
      :data-page-id="page.id"
      :class="{ active: page.id === appStore.state.activePageId, dragging: draggedId === page.id }"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="page.id === appStore.state.activePageId"
        @pointerdown="startDrag($event, page.id)"
        @pointermove="moveDrag"
        @pointerup="finishDrag"
        @pointercancel="finishDrag"
        @contextmenu.prevent="openMenu($event, page.id)"
        @click="selectPage(page.id)"
      >
        {{ page.title }}
      </button>
      <button
        type="button"
        aria-label="关闭页面"
        title="关闭页面"
        @click="appStore.closePage(page.id)"
      >
        <X :size="14" :stroke-width="1.75" aria-hidden="true" />
      </button>
    </div>

    <div
      v-if="menu"
      class="page-tab-context-menu"
      role="menu"
      data-testid="page-tab-context-menu"
      :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
    >
      <button type="button" role="menuitem" @click="handleCloseCurrent">关闭当前</button>
      <button type="button" role="menuitem" :disabled="!hasRightTabs" @click="handleCloseRight">
        关闭右侧
      </button>
      <button type="button" role="menuitem" @click="handleCloseAll">关闭全部</button>
    </div>
  </div>
</template>

<style scoped>
.page-tabs {
  display: flex;
  flex-shrink: 0;
  gap: 4px;
  overflow: auto;
  padding: 6px 16px 0;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--surface);
}
.page-tab {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 38px;
  padding: 6px 10px;
  border-radius: 12px 12px 0 0;
  color: var(--muted);
}
.page-tab.active {
  background: var(--surface);
  color: var(--accent);
}
.page-tab.dragging {
  opacity: 0.65;
  background: var(--hover);
}
.page-tab:hover {
  background: var(--hover);
}
.page-tab.active::after {
  position: absolute;
  content: "";
  inset: auto 10px 0;
  height: 2px;
  border-radius: 999px;
  background: var(--accent);
}
button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 0;
  border-radius: 0;
  line-height: 20px;
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: 13px;
  white-space: nowrap;
}
.page-tab button[role="tab"] {
  user-select: none;
  touch-action: pan-y;
  cursor: grab;
}
.page-tab.dragging button[role="tab"] {
  cursor: grabbing;
}
.page-tab button[role="tab"]:hover {
  background: transparent;
  color: inherit;
}
.page-tab button:last-child {
  flex-shrink: 0;
  opacity: 0;
  pointer-events: none;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  color: var(--muted);
}
.page-tab.active button:last-child,
.page-tab:hover button:last-child,
.page-tab:focus-within button:last-child {
  opacity: 1;
  pointer-events: auto;
}
.page-tab button:last-child:hover {
  background: var(--accent-soft);
}
.page-tab-context-menu {
  position: fixed;
  z-index: 80;
  display: grid;
  min-width: 140px;
  padding: 4px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--layer, var(--surface));
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.14);
}
.page-tab-context-menu button {
  justify-content: flex-start;
  padding: 7px 10px;
  border-radius: 7px;
  color: var(--fg);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.page-tab-context-menu button:hover:not(:disabled) {
  background: var(--hover);
}
.page-tab-context-menu button:disabled {
  color: var(--muted);
  opacity: 0.5;
  cursor: not-allowed;
}
@media (pointer: coarse) {
  .page-tab button:last-child {
    opacity: 1;
    pointer-events: auto;
  }
}
</style>
