<script setup lang="ts">
import AppButton from "./AppButton.vue";
import {
  BookOpen,
  Coins,
  Link,
  LogOut,
  Mic,
  Monitor,
  Moon,
  PanelLeft,
  PanelRight,
  Sparkles,
  SquareTerminal,
  Sun,
  Upload,
  UserRound,
} from "@lucide/vue";
import { computed, ref } from "vue";
import { uploadMultipart } from "../api/client";
import { commands, type PageRegistration, pages, tabs } from "../core/pluginRegistry";
import { appStore, type RecentClassItem } from "../stores/app";
import AppDropdown from "./AppDropdown.vue";
import AppSelect from "./AppSelect.vue";

const emit = defineEmits<{ togglePanel: [side: "left" | "right"] }>();

const theme = computed(() => appStore.state.themeMode);
const user = computed(() => appStore.state.user);
const credits = computed(() => appStore.state.credits);
const sttMinutesLabel = computed(() => {
  const sec = Math.max(0, credits.value?.stt ?? 0);
  const mins = Math.floor(sec / 60);
  return `${mins} 分 (${sec}s)`;
});
const llmCreditsLabel = computed(() => credits.value?.llm.toLocaleString());

const themeOptions = [
  { value: "system", label: "系统", icon: Monitor },
  { value: "light", label: "浅色", icon: Sun },
  { value: "dark", label: "深色", icon: Moon },
] as const;
const groups = [
  { id: "course", title: "课程" },
  { id: "view", title: "视图" },
  { id: "settings", title: "设置" },
  { id: "debug", title: "调试" },
] as const;

const left = computed(() => tabs.some((tab) => tab.side === "left"));
const right = computed(() => tabs.some((tab) => tab.side === "right"));
const recent = computed(() => pages.some((page) => page.id === "class-player"));
const remote = computed(() => pages.some((page) => page.id === "manual-play"));
const upload = computed(
  () =>
    appStore.state.plugins.includes("input") &&
    appStore.can("input.recording.upload") &&
    appStore.can("prepare.run"),
);
const menuGroups = computed(() =>
  groups.filter(({ id }) => {
    if (id === "course") return recent.value || remote.value || upload.value;
    return (id === "view" && (left.value || right.value)) || pages.some((page) => page.menu === id);
  }),
);

const uploadInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const recentClasses = computed(() => (recent.value ? appStore.state.recentClasses : []));

function openPage(page: PageRegistration): void {
  appStore.openPage({ id: page.id, title: page.title, kind: page.id, props: {} });
}
function openRecentClass(item: RecentClassItem): void {
  if (!recent.value) return;
  appStore.selectClass(item.classId, item.courseId || undefined);
  appStore.openPage({
    id: `class:${item.classId}`,
    title: item.title,
    kind: "class-player",
    props: {
      classId: item.classId,
      ...(item.courseId ? { courseId: item.courseId } : {}),
    },
  });
}
function openRemoteUrlPage(): void {
  appStore.openPage({
    id: "manual-play",
    title: "远程 URL 视频",
    kind: "manual-play",
    props: {},
  });
}
function triggerLocalUpload(): void {
  if (uploading.value) return;
  uploadInput.value?.click();
}
function stemFromName(name: string): string {
  const trimmed = name.trim();
  const dot = trimmed.lastIndexOf(".");
  return dot > 0 ? trimmed.slice(0, dot) : trimmed || "本地视频";
}
async function handleLocalUpload(event: Event): Promise<void> {
  const target = event.target as HTMLInputElement;
  const file = target.files?.[0];
  target.value = "";
  if (!file || !upload.value || uploading.value) return;
  uploading.value = true;
  const title = stemFromName(file.name);
  try {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("title", title);
    formData.append("auto_note", String(appStore.can("notes.generate")));
    const result = await uploadMultipart<{ class_id: string }>("/api/input/upload", formData);
    window.dispatchEvent(new Event("input:refresh"));
    if (appStore.can("input.course.read")) appStore.selectClass(result.class_id);
    appStore.openPage({
      id: `class:${result.class_id}`,
      title,
      kind: "class-player",
      props: { classId: result.class_id },
    });
    appStore.toast(`已上传并加入默认课程：${title}`);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return;
    appStore.toast(error instanceof Error ? error.message : String(error), "error");
  } finally {
    uploading.value = false;
  }
}
async function handleLogout(): Promise<void> {
  await appStore.logout();
}
</script>

<template>
  <header class="navbar">
    <a class="brand" href="/" aria-label="SJTU-Skipper 首页"
      ><img src="/static/favicon.svg" width="24" height="24" alt=""><span>SJTU-Skipper</span></a
    >
    <div class="drawer-actions">
      <button v-if="left" type="button" @click="emit('togglePanel', 'left')">
        <PanelLeft :size="16" aria-hidden="true" />课程
      </button><button v-if="right" type="button" @click="emit('togglePanel', 'right')">
        <PanelRight :size="16" aria-hidden="true" />生成
      </button>
    </div>
    <nav class="page-menu" aria-label="页面菜单">
      <AppDropdown
        v-for="group in menuGroups"
        :key="group.id"
        :title="group.title"
        :show-chevron="false"
        compact
      >
        <template v-if="group.id === 'course'">
          <div v-if="recent" class="menu-section-label">最近课程</div>
          <button
            v-for="item in recentClasses"
            :key="item.classId"
            type="button"
            @click="openRecentClass(item)"
          >
            <BookOpen :size="15" aria-hidden="true" />
            <span class="recent-title">{{ item.title }}</span>
          </button>
          <div v-if="recent && !recentClasses.length" class="menu-empty">暂无最近课程</div>
          <hr v-if="recent && (remote || upload)" class="menu-divider">
          <button v-if="remote" type="button" @click="openRemoteUrlPage">
            <Link :size="16" aria-hidden="true" />
            远程 URL 视频
          </button>
          <button v-if="upload" type="button" :disabled="uploading" @click="triggerLocalUpload">
            <Upload :size="16" aria-hidden="true" />
            {{ uploading ? "正在上传…" : "本地上传" }}
          </button>
        </template>
        <template v-else>
          <button
            v-for="page in pages.filter((item) => item.menu === group.id)"
            :key="page.id"
            type="button"
            @click="openPage(page)"
          >
            <component :is="page.icon" :size="16" aria-hidden="true" />
            {{ page.title }}
          </button>
          <template v-if="group.id === 'view'"
            ><button v-if="left" type="button" @click="emit('togglePanel', 'left')">
              <PanelLeft :size="16" aria-hidden="true" />切换课程面板
            </button><button v-if="right" type="button" @click="emit('togglePanel', 'right')">
              <PanelRight :size="16" aria-hidden="true" />切换生成面板
            </button></template
          >
        </template>
      </AppDropdown>
      <input
        v-if="upload"
        ref="uploadInput"
        type="file"
        accept="video/*,audio/*"
        style="display: none"
        @change="handleLocalUpload"
      >
    </nav>
    <span class="spacer"></span>

    <div v-if="credits" class="quota-pills" data-testid="navbar-quota-bar">
      <span
        class="quota-pill"
        :class="{ exhausted: credits.stt <= 0 }"
        :title="`语音转写剩余额度：${credits.stt} 秒`"
        data-testid="quota-stt"
      >
        <Mic :size="13" aria-hidden="true" />
        STT {{ sttMinutesLabel }}
      </span>
      <span
        class="quota-pill"
        :class="{ exhausted: credits.llm <= 0 }"
        :title="`LLM/VLM 剩余额度：${credits.llm} credits`"
        data-testid="quota-llm"
      >
        <Sparkles :size="13" aria-hidden="true" />
        LLM {{ llmCreditsLabel }}
      </span>
    </div>

    <AppDropdown
      v-if="user"
      :title="user.display_name || user.login_id || `用户 #${user.id}`"
      :icon="UserRound"
      compact
    >
      <div class="user-summary" data-testid="user-menu-summary">
        <strong>{{ user.display_name || user.login_id }}</strong>
        <small>
          <template v-if="user.auth_mode === 'email'">非校内登录 · {{ user.login_id }}</template>
          <template v-else>Canvas ID: {{ user.canvas_user_id }}</template>
        </small>
        <small v-if="credits" class="menu-quota"
          ><Coins :size="12" aria-hidden="true" /> STT {{ credits.stt }}s / LLM
          {{ llmCreditsLabel }}</small
        >
      </div>
      <button type="button" data-testid="logout-button" @click="handleLogout">
        <LogOut :size="16" aria-hidden="true" />
        退出登录
      </button>
    </AppDropdown>

    <AppSelect
      :model-value="theme"
      :options="themeOptions"
      aria-label="主题"
      compact
      @update:model-value="appStore.setTheme($event)"
    />
    <AppButton
      variant="text"
      :icon="SquareTerminal"
      v-if="commands.length"
      aria-label="打开命令面板"
      @click="appStore.state.paletteOpen = true"
      >命令</AppButton
    >
  </header>
</template>

<style scoped>
.navbar {
  display: flex;
  flex-shrink: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-height: 56px;
  padding: 8px 16px;
  background: var(--layer);
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-right: 12px;
  white-space: nowrap;
  text-decoration: none;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.015em;
}
.brand span {
  background: var(--brand-text-gradient);
  background-clip: text;
  color: transparent;
}
.page-menu {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
}
.quota-pills {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.quota-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--fg);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.quota-pill.exhausted {
  border-color: var(--error);
  color: var(--error);
}
.user-summary {
  display: grid;
  gap: 2px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
}
.user-summary small {
  color: var(--muted);
}
.menu-quota {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 2px;
}
.menu-section-label {
  padding: 4px 10px 2px;
  color: var(--muted);
  font-size: 11px;
  font-weight: 600;
}
.menu-empty {
  padding: 4px 10px 6px;
  color: var(--muted);
  font-size: 12px;
}
.menu-divider {
  margin: 4px 6px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
}
.recent-title {
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  border: 0;
  border-radius: 999px;
  padding: 6px 12px;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
}
button:hover {
  color: var(--fg);
  background: var(--hover);
}
.spacer {
  flex: 1;
}
.drawer-actions {
  display: none;
}
@media (max-width: 1023px) {
  .drawer-actions {
    display: flex;
  }
  .page-menu {
    display: none;
  }
}
@media (max-width: 680px) {
  .quota-pills {
    display: none;
  }
}
@media (max-width: 480px) {
  .navbar {
    padding: 6px 8px;
    gap: 2px;
  }
  .brand {
    margin-right: 2px;
    font-size: 14px;
  }
  .brand img {
    width: 20px;
  }
  button {
    padding-inline: 8px;
  }
}
</style>
