<script setup lang="ts">
import { computed } from "vue";
import {
  Coins,
  LogOut,
  Mic,
  Monitor,
  Moon,
  PanelLeft,
  PanelRight,
  Sparkles,
  SquareTerminal,
  Sun,
  UserRound,
} from "@lucide/vue";
import AppDropdown from "./AppDropdown.vue";
import AppSelect from "./AppSelect.vue";
import {
  pages,
  commands,
  type CommandRegistration,
  type PageRegistration,
} from "../core/pluginRegistry";
import { appStore } from "../stores/app";
const emit = defineEmits<{ togglePanel: [side: "left" | "right"] }>();

const theme = computed(() => appStore.state.themeMode);
const user = computed(() => appStore.state.user);
const credits = computed(() => appStore.state.credits);
const sttMinutesLabel = computed(() => {
  const sec = Math.max(0, credits.value.stt);
  const mins = Math.floor(sec / 60);
  return `${mins} 分 (${sec}s)`;
});
const llmCreditsLabel = computed(() => credits.value.llm.toLocaleString());

const themeOptions = [
  { value: "system", label: "系统", icon: Monitor },
  { value: "light", label: "浅色", icon: Sun },
  { value: "dark", label: "深色", icon: Moon },
] as const;
const refreshCommand = computed(() => commands.find((item) => item.id === "input.refresh"));
const menuGroups = [
  { id: "course", title: "课程" },
  { id: "view", title: "视图" },
  { id: "debug", title: "调试" },
] as const;
function openPage(page: PageRegistration): void {
  appStore.openPage({ id: page.id, title: page.title, kind: page.id, props: {} });
}
async function runCommand(command: CommandRegistration): Promise<void> {
  try {
    await command.run();
  } catch (error) {
    appStore.toast(error instanceof Error ? error.message : String(error), "error");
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
      <button type="button" @click="emit('togglePanel', 'left')">
        <PanelLeft :size="16" aria-hidden="true" />课程
      </button><button type="button" @click="emit('togglePanel', 'right')">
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
        <button
          v-for="page in pages.filter((item) => item.menu === group.id)"
          :key="page.id"
          type="button"
          @click="openPage(page)"
        >
          <component :is="page.icon" :size="16" aria-hidden="true" />
          {{ page.title }}
        </button>
        <button
          v-if="group.id === 'course' && refreshCommand"
          type="button"
          @click="runCommand(refreshCommand)"
        >
          <component :is="refreshCommand.icon" :size="16" aria-hidden="true" />
          {{ refreshCommand.title }}
        </button>
        <template v-if="group.id === 'view'"
          ><button type="button" @click="emit('togglePanel', 'left')">
            <PanelLeft :size="16" aria-hidden="true" />切换课程面板
          </button><button type="button" @click="emit('togglePanel', 'right')">
            <PanelRight :size="16" aria-hidden="true" />切换生成面板
          </button></template
        >
      </AppDropdown>
    </nav>
    <span class="spacer"></span>

    <div
      v-if="user"
      class="quota-pills"
      aria-label="账户额度余额"
      data-testid="navbar-quota-bar"
    >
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
          <template v-if="user.is_admin"> · 管理员</template>
        </small>
        <small class="menu-quota"><Coins :size="12" aria-hidden="true" /> STT {{ credits.stt }}s / LLM {{ llmCreditsLabel }}</small>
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
    <button type="button" aria-label="打开命令面板" @click="appStore.state.paletteOpen = true">
      <SquareTerminal :size="16" aria-hidden="true" />命令
    </button>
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
