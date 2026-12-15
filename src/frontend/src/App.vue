<script setup lang="ts">
import AppButton from "./components/AppButton.vue";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import CommandPalette from "./components/CommandPalette.vue";
import LoginPage from "./components/LoginPage.vue";
import SplitWorkspace from "./components/SplitWorkspace.vue";
import ToastBanner from "./components/ToastBanner.vue";
import { commands, mountEnabledPlugins, pages, tabs } from "./core/pluginRegistry";
import { appStore } from "./stores/app";

const ready = ref(false);
const startupError = ref("");
const authRequired = computed(() => appStore.state.authRequired);
let generation = 0;

function onKeydown(event: KeyboardEvent): void {
  if (!ready.value || authRequired.value || !commands.length) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "p") {
    event.preventDefault();
    appStore.state.paletteOpen = !appStore.state.paletteOpen;
  }
}

function onUnauthorized(): void {
  ++generation;
  ready.value = false;
  appStore.clearSession();
}

onUnmounted(() => {
  window.removeEventListener("keydown", onKeydown);
  window.removeEventListener("auth:unauthorized", onUnauthorized);
  ++generation;
  appStore.clearSession(false);
});

async function initialize(
  refreshed?: Awaited<ReturnType<typeof appStore.loadBootstrap>>,
): Promise<void> {
  const current = ++generation;
  if (!refreshed) appStore.clearSession(false);
  else appStore.resetWorkspace();
  startupError.value = "";
  ready.value = false;
  try {
    const boot = refreshed ?? (await appStore.loadBootstrap());
    if (!boot || current !== generation) {
      return;
    }
    appStore.connectWebSocket(async (invalidated) => {
      if (current !== generation) return;
      if (invalidated) {
        ready.value = false;
        appStore.resetWorkspace();
        appStore.clearAccess();
      }
      try {
        const data = await appStore.loadBootstrap();
        if (!data || current !== generation) return;
        appStore.disconnectWebSocket();
        await initialize(data);
      } catch {
        if (current === generation && appStore.state.authenticated) appStore.retryConnection();
      }
    });
    await mountEnabledPlugins(["scheduler", "debug", ...boot.plugins], appStore.can);
    if (current !== generation || !appStore.can("account.login")) return;
    appStore.initializeNavigation([...pages, ...tabs].map((page) => page.id));
    ready.value = true;
  } catch (error) {
    if (current !== generation || authRequired.value) return;
    appStore.clearSession(false);
    startupError.value = error instanceof Error ? error.message : String(error);
  }
}

watch(authRequired, (required) => {
  if (required) {
    ++generation;
    ready.value = false;
  }
});

onMounted(() => {
  appStore.initializeTheme();
  window.addEventListener("keydown", onKeydown);
  window.addEventListener("auth:unauthorized", onUnauthorized);
  void initialize();
});
</script>

<template>
  <LoginPage v-if="authRequired" @authenticated="initialize" />
  <SplitWorkspace v-else-if="ready" />
  <div v-else-if="startupError" class="loading" role="alert">
    <p>启动失败：{{ startupError }}</p>
    <AppButton variant="primary" @click="initialize()">重新加载</AppButton>
  </div>
  <div v-else class="loading">正在加载…</div>
  <CommandPalette v-if="ready && !authRequired" />
  <ToastBanner />
</template>

<style scoped>
.loading {
  display: grid;
  min-height: 100vh;
  place-items: center;
  color: var(--muted);
}
</style>
