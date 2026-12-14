<script setup lang="ts">
import { ChevronLeft, ChevronRight, X } from "@lucide/vue";
import { computed, onMounted, onUnmounted, ref } from "vue";
import { commands, pages, type SidebarSide, tabs } from "../core/pluginRegistry";
import { logViewKey } from "../plugins/agent/navigation";
import { appStore } from "../stores/app";
import AppNavbar from "./AppNavbar.vue";
import PageTabs from "./PageTabs.vue";
import TabSidebar from "./TabSidebar.vue";
import ViewContainer from "./ViewContainer.vue";

const workspace = ref<HTMLElement | null>(null);
const leftTabId = ref(localStorage.getItem("lecture-agent.tab.left") ?? "");
const rightTabId = ref(localStorage.getItem("lecture-agent.tab.right") ?? "");
const leftTabs = computed(() => tabs.filter((tab) => tab.side === "left"));
const rightTabs = computed(() => tabs.filter((tab) => tab.side === "right"));
const selectedLeft = computed(
  () => leftTabs.value.find((tab) => tab.id === leftTabId.value) ?? leftTabs.value[0],
);
const selectedRight = computed(
  () => rightTabs.value.find((tab) => tab.id === rightTabId.value) ?? rightTabs.value[0],
);
const collapsed = ref({
  left: localStorage.getItem("lecture-agent.sidebar.left") === "true",
  right: localStorage.getItem("lecture-agent.sidebar.right") === "true",
});
const mobilePanel = ref<SidebarSide | null>(null);
const widths = ref({
  left: Number(localStorage.getItem("lecture-agent.sidebar.left.w")) || 280,
  right: Number(localStorage.getItem("lecture-agent.sidebar.right.w")) || 330,
});
const activePage = appStore.activePage;
function pageComponent(kind: string) {
  return (pages.find((page) => page.id === kind) ?? tabs.find((tab) => tab.id === kind))?.component;
}
const phaseCounts = computed(() => {
  let running = 0;
  let pending = 0;
  for (const phase of appStore.state.schedulerState.phases) {
    if (phase.state === "running") ++running;
    else if (phase.state === "pending") ++pending;
  }
  return { running, pending };
});
const desktop = window.matchMedia("(min-width: 1024px)");
const isDesktop = ref(desktop.matches);
function selectTab(side: SidebarSide, id: string): void {
  if (side === "left") leftTabId.value = id;
  else rightTabId.value = id;
  localStorage.setItem(`lecture-agent.tab.${side}`, id);
}
function togglePanel(side: SidebarSide): void {
  if (!desktop.matches) {
    mobilePanel.value = mobilePanel.value === side ? null : side;
    return;
  }
  collapsed.value[side] = !collapsed.value[side];
  localStorage.setItem(`lecture-agent.sidebar.${side}`, String(collapsed.value[side]));
}
function clampWidth(value: number): number {
  const available = workspace.value?.clientWidth ?? window.innerWidth;
  return Math.round(Math.min(available / 3, Math.max(available / 6, value)));
}
function resize(event: PointerEvent, side: SidebarSide): void {
  if (event.button !== 0 || !desktop.matches) return;
  event.preventDefault();
  const handle = event.currentTarget as HTMLElement;
  const bounds = (workspace.value as HTMLElement).getBoundingClientRect();
  handle.setPointerCapture(event.pointerId);
  const move = (pointer: PointerEvent): void => {
    widths.value[side] = clampWidth(
      side === "left" ? pointer.clientX - bounds.left : bounds.right - pointer.clientX,
    );
  };
  const stop = (): void => {
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", stop);
    handle.removeEventListener("pointercancel", stop);
    localStorage.setItem(`lecture-agent.sidebar.${side}.w`, String(widths.value[side]));
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
}
function resizeKey(event: KeyboardEvent, side: SidebarSide): void {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const direction = event.key === "ArrowRight" ? 1 : -1;
  widths.value[side] = clampWidth(widths.value[side] + direction * (side === "left" ? 20 : -20));
  localStorage.setItem(`lecture-agent.sidebar.${side}.w`, String(widths.value[side]));
}
function resetWidth(side: SidebarSide): void {
  widths.value[side] = clampWidth(side === "left" ? 280 : 330);
  localStorage.removeItem(`lecture-agent.sidebar.${side}.w`);
}
function layoutChanged(): void {
  isDesktop.value = desktop.matches;
  mobilePanel.value = null;
  widths.value.left = clampWidth(widths.value.left);
  widths.value.right = clampWidth(widths.value.right);
}
function closeDrawer(event: KeyboardEvent): void {
  if (event.key === "Escape") mobilePanel.value = null;
}
onMounted(() => {
  layoutChanged();
  window.addEventListener("resize", layoutChanged);
  window.addEventListener("keydown", closeDrawer);
});
onUnmounted(() => {
  window.removeEventListener("resize", layoutChanged);
  window.removeEventListener("keydown", closeDrawer);
});
</script>

<template>
  <div class="workspace-shell">
    <AppNavbar @toggle-panel="togglePanel" />
    <div
      ref="workspace"
      class="workspace"
      :class="{
        'left-collapsed': collapsed.left || !leftTabs.length,
        'right-collapsed': collapsed.right || !rightTabs.length,
      }"
      :style="{ '--left-width': `${widths.left}px`, '--right-width': `${widths.right}px` }"
    >
      <button
        v-if="mobilePanel"
        class="drawer-backdrop"
        type="button"
        aria-label="关闭侧栏"
        @click="mobilePanel = null"
      />
      <aside
        class="side-panel left-panel"
        :class="{ 'drawer-open': mobilePanel === 'left' }"
        aria-label="课程"
      >
        <header class="panel-header">
          <h2>课程</h2>
          <div class="panel-actions">
            <div id="left-panel-actions" />
            <button
              type="button"
              aria-label="收起课程面板"
              title="收起课程面板"
              @click="togglePanel('left')"
            >
              <X :size="16" :stroke-width="1.75" aria-hidden="true" />
            </button>
          </div>
        </header>
        <TabSidebar
          side="left"
          :active-id="selectedLeft?.id ?? ''"
          @select="selectTab('left', $event)"
        />
        <div class="panel-content">
          <ViewContainer :active="isDesktop ? !collapsed.left : mobilePanel === 'left'">
            <KeepAlive
              ><component
                :is="selectedLeft?.component"
                v-if="selectedLeft?.component"
                :key="selectedLeft.id"
              /></KeepAlive
            >
          </ViewContainer>
        </div>
      </aside>
      <hr
        class="split-resizer left-resizer"
        aria-label="调整课程面板宽度"
        aria-orientation="vertical"
        :aria-valuenow="widths.left"
        tabindex="0"
        @pointerdown="resize($event, 'left')"
        @keydown="resizeKey($event, 'left')"
        @dblclick="resetWidth('left')"
      >
      <main class="main-panel">
        <PageTabs />
        <div class="page-content">
          <template
            v-for="page in appStore.state.openPages"
            :key="page.kind === 'agent-log' ? logViewKey(page) : page.id"
          >
            <ViewContainer :active="page.id === appStore.state.activePageId">
              <component
                :is="pageComponent(page.kind)"
                v-if="pageComponent(page.kind)"
                v-show="page.id === appStore.state.activePageId"
                v-bind="
                  page.kind === 'reader' || page.kind === 'agent-log'
                    ? { ...page.props, pageId: page.id }
                    : page.props
                "
              />
            </ViewContainer>
          </template>
          <div v-if="!activePage" class="welcome-empty">
            <img src="/static/favicon.svg" width="56" height="56" alt="">
            <h1>未打开页面</h1>
            <p v-if="commands.length">按 Ctrl+P 打开命令面板．</p>
          </div>
        </div>
      </main>
      <hr
        class="split-resizer right-resizer"
        aria-label="调整生成面板宽度"
        aria-orientation="vertical"
        :aria-valuenow="widths.right"
        tabindex="0"
        @pointerdown="resize($event, 'right')"
        @keydown="resizeKey($event, 'right')"
        @dblclick="resetWidth('right')"
      >
      <aside
        class="side-panel right-panel"
        :class="{ 'drawer-open': mobilePanel === 'right' }"
        aria-label="生成"
      >
        <header class="panel-header">
          <h2>生成</h2>
          <button
            type="button"
            aria-label="收起生成面板"
            title="收起生成面板"
            @click="togglePanel('right')"
          >
            <X :size="16" :stroke-width="1.75" aria-hidden="true" />
          </button>
        </header>
        <TabSidebar
          side="right"
          :active-id="selectedRight?.id ?? ''"
          @select="selectTab('right', $event)"
        />
        <div class="panel-content">
          <ViewContainer :active="isDesktop ? !collapsed.right : mobilePanel === 'right'">
            <KeepAlive
              ><component
                :is="selectedRight?.component"
                v-if="selectedRight?.component"
                :key="selectedRight.id"
              /></KeepAlive
            >
          </ViewContainer>
        </div>
      </aside>
      <button
        v-if="collapsed.left && leftTabs.length"
        class="sidebar-restore restore-left"
        type="button"
        aria-label="展开课程面板"
        @click="togglePanel('left')"
      >
        <ChevronRight :size="16" :stroke-width="1.75" aria-hidden="true" />
      </button>
      <button
        v-if="collapsed.right && rightTabs.length"
        class="sidebar-restore restore-right"
        type="button"
        aria-label="展开生成面板"
        @click="togglePanel('right')"
      >
        <ChevronLeft :size="16" :stroke-width="1.75" aria-hidden="true" />
      </button>
    </div>
    <footer class="statusbar" role="status">
      <span class="connection-dot" :class="{ connected: appStore.state.connected }" />
      <span>{{ appStore.state.connected ? "已连接" : "连接中" }}</span>
      <span v-if="appStore.can('scheduler.state.read')">运行中 {{ phaseCounts.running }}</span
      ><span v-if="appStore.can('scheduler.state.read')">等待中 {{ phaseCounts.pending }}</span>
      <span v-for="pool in appStore.state.schedulerState.pools" :key="pool.id"
        >{{ pool.title }} {{ pool.used }}/{{ pool.limit }}</span
      >
    </footer>
  </div>
</template>

<style scoped>
.workspace-shell {
  display: flex;
  flex-direction: column;
  height: 100dvh;
  overflow: hidden;
  background: var(--layer);
}
.workspace {
  position: relative;
  display: grid;
  flex: 1;
  min-height: 0;
  grid-template-columns: var(--left-width) 6px minmax(0, 1fr) 6px var(--right-width);
}
.side-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--layer);
}
.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px 8px;
}
.panel-actions {
  display: flex;
  align-items: center;
  min-height: 32px;
  gap: 4px;
  margin-left: auto;
}
.panel-header h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--muted);
}
.panel-header button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 28px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  width: 28px;
  height: 28px;
  background: transparent;
  color: var(--muted);
  font-size: 20px;
}
.panel-header button:hover {
  background: var(--hover);
}
.panel-content {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 12px 12px;
}
.left-panel .panel-content {
  padding: 8px 8px 12px;
}
.main-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border-radius: 16px 16px 0 0;
  background: var(--surface);
}
.page-content {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background-image: var(--surface-glow);
  background-repeat: no-repeat;
}
.welcome-empty {
  display: flex;
  min-height: 100%;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 12px;
  padding: 32px;
  text-align: center;
}
.welcome-empty h1 {
  margin: 0;
  font-size: 20px;
  color: var(--accent);
}
.welcome-empty p {
  max-width: 420px;
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}
.split-resizer {
  position: relative;
  width: 6px;
  height: auto;
  margin: 0;
  border: 0;
  overflow: visible;
  touch-action: none;
  cursor: col-resize;
}
.split-resizer::after {
  content: "";
  position: absolute;
  inset: 16px 2px;
  border-radius: 2px;
}
.split-resizer:hover::after,
.split-resizer:focus-visible::after {
  background: var(--accent);
}
.left-collapsed {
  grid-template-columns: 0 0 minmax(0, 1fr) 6px var(--right-width);
}
.right-collapsed {
  grid-template-columns: var(--left-width) 6px minmax(0, 1fr) 0 0;
}
.left-collapsed.right-collapsed {
  grid-template-columns: 0 0 minmax(0, 1fr) 0 0;
}
.left-collapsed .left-panel,
.left-collapsed .left-resizer,
.right-collapsed .right-panel,
.right-collapsed .right-resizer {
  visibility: hidden;
}
.sidebar-restore {
  position: absolute;
  top: 45%;
  width: 24px;
  height: 48px;
  padding: 0;
  border: 1px solid var(--border-subtle);
  background: var(--surface-raised);
  box-shadow: var(--shadow-sm);
  color: var(--muted);
  z-index: 2;
}
.restore-left {
  left: 0;
  border-radius: 0 12px 12px 0;
}
.restore-right {
  right: 0;
  border-radius: 12px 0 0 12px;
}
.statusbar {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 16px;
  min-height: 36px;
  padding: 6px 18px;
  overflow-x: auto;
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
}
.connection-dot {
  width: 7px;
  height: 7px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--accent);
}
.connection-dot.connected {
  background: var(--success);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--success) 20%, transparent);
}
.drawer-backdrop {
  display: none;
}
@media (max-width: 1023px) {
  .workspace,
  .workspace.left-collapsed,
  .workspace.right-collapsed {
    display: flex;
  }
  .main-panel {
    flex: 1;
    border-radius: 0;
  }
  .split-resizer,
  .sidebar-restore {
    display: none;
  }
  .left-panel {
    left: 0;
  }
  .right-panel {
    right: 0;
  }
  .side-panel,
  .left-collapsed .left-panel,
  .right-collapsed .right-panel {
    display: none;
    visibility: visible;
    position: absolute;
    top: 0;
    bottom: 0;
    z-index: 12;
    width: min(370px, 90vw);
    box-shadow: var(--shadow-lg);
  }
  .side-panel.drawer-open {
    display: flex;
  }
  .drawer-backdrop {
    display: block;
    position: absolute;
    inset: 0;
    z-index: 11;
    border: 0;
    background: rgb(0 0 0 / 40%);
  }
}
</style>
