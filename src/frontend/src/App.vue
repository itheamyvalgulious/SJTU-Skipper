<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { mountEnabledPlugins, pages, tabs } from "./core/pluginRegistry";
import { appStore } from "./stores/app";
import CommandPalette from "./components/CommandPalette.vue";
import LoginPage from "./components/LoginPage.vue";
import SplitWorkspace from "./components/SplitWorkspace.vue";
import ToastBanner from "./components/ToastBanner.vue";

const ready = ref(false);
const startupError = ref("");
const authRequired = computed(() => appStore.state.authRequired);
let initializing = false;

function onKeydown(event: KeyboardEvent): void {
  if (!ready.value || authRequired.value) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "p") {
    event.preventDefault();
    appStore.state.paletteOpen = !appStore.state.paletteOpen;
  }
}

function onUnauthorized(): void {
  ready.value = false;
  appStore.disconnectWebSocket();
  appStore.disposeNavigation();
  appStore.state.authenticated = false;
  appStore.state.authRequired = true;
}

onUnmounted(() => {
  window.removeEventListener("keydown", onKeydown);
  window.removeEventListener("auth:unauthorized", onUnauthorized);
  appStore.disconnectWebSocket();
  appStore.disposeNavigation();
});

async function initialize(): Promise<void> {
  if (initializing) return;
  initializing = true;
  startupError.value = "";
  ready.value = false;
  try {
    const boot = await appStore.loadBootstrap();
    if (!boot) {
      return;
    }
    await mountEnabledPlugins(Array.from(new Set(["scheduler", ...(boot.plugins ?? [])])));
    appStore.initializeNavigation([...pages, ...tabs].map((page) => page.id));
    appStore.connectWebSocket();
    ready.value = true;
  } catch (error) {
    startupError.value = error instanceof Error ? error.message : String(error);
  } finally {
    initializing = false;
  }
}

watch(authRequired, (required) => {
  if (required) {
    ready.value = false;
  }
});

watch(
  () => appStore.state.authenticated,
  (isAuthed) => {
    if (isAuthed && !ready.value && !initializing) {
      void initialize();
    }
  },
);

onMounted(() => {
  window.addEventListener("keydown", onKeydown);
  window.addEventListener("auth:unauthorized", onUnauthorized);
  appStore.initializeTheme();
  void initialize();
});
</script>

<template>
  <LoginPage v-if="authRequired" @authenticated="initialize" />
  <SplitWorkspace v-else-if="ready" />
  <div v-else-if="startupError" class="loading" role="alert">
    <p>启动失败：{{ startupError }}</p>
    <button type="button" @click="initialize">重新加载</button>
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
