import { computed, reactive, watch } from "vue";
import { requestJson } from "../api/client";
import type {
  AgentLogSession,
  BootstrapResponse,
  SchedulerProgress,
  SchedulerState,
  WsEvent,
} from "../api/schemas";
import { WsClient } from "../api/ws";

export type ThemeMode = "system" | "light" | "dark";

export interface OpenPage {
  id: string;
  title: string;
  kind: string;
  props: { classId?: string; activeKey?: string; sessionId?: string; agentId?: string };
}

export interface ToastItem {
  id: number;
  message: string;
  level: "info" | "error";
}

const emptyScheduler = (): SchedulerState => ({ pools: [], phase_order: [], phases: [] });

const state = reactive({
  schedulerState: emptyScheduler(),
  agentLogSessions: [] as AgentLogSession[],
  selectedClassId: "",
  openPages: [] as OpenPage[],
  activePageId: "",
  themeMode: "system" as ThemeMode,
  paletteOpen: false,
  toasts: [] as ToastItem[],
  connected: false,
});

let nextToastId = 1;
let ws: WsClient | null = null;
let defaultClassId = "";
let stopNavigation: (() => void) | undefined;
let restoreNavigation: (() => void) | undefined;
let restoringNavigation = false;
const navigationProps: Record<keyof OpenPage["props"], true> = {
  classId: true,
  activeKey: true,
  sessionId: true,
  agentId: true,
};

function navigationUrl(): URL {
  const url = new URL(location.href);
  const pages = state.openPages.map((page) => ({
    ...page,
    props: Object.fromEntries(
      Object.entries(page.props).filter(([key]) => Object.hasOwn(navigationProps, key)),
    ),
  }));
  url.searchParams.set("pages", JSON.stringify(pages));
  if (state.activePageId) url.searchParams.set("page", state.activePageId);
  else url.searchParams.delete("page");
  if (state.selectedClassId) url.searchParams.set("class", state.selectedClassId);
  else url.searchParams.delete("class");
  return url;
}

function setTheme(mode: ThemeMode): void {
  state.themeMode = mode;
  document.documentElement.dataset.theme = mode;
  document.documentElement.style.colorScheme = mode === "system" ? "light dark" : mode;
  localStorage.setItem("sjtu-skipper.theme", mode);
}

function toast(message: string, level: ToastItem["level"] = "info"): void {
  if (state.toasts.some((item) => item.message === message && item.level === level)) return;
  const item = { id: nextToastId++, message, level };
  state.toasts.push(item);
  window.setTimeout(() => {
    const index = state.toasts.findIndex((candidate) => candidate.id === item.id);
    if (index >= 0) state.toasts.splice(index, 1);
  }, 4_000);
}

function applySchedulerProgress(scheduler: SchedulerState, update: SchedulerProgress): void {
  const phase = scheduler.phases.find(
    (item) => item.class_id === update.class_id && item.phase === update.phase,
  );
  if (!phase || phase.state === "completed" || phase.meta.cancelled) return;
  if (update.target === "step") {
    const step = phase.groups
      .find((group) => group.id === update.group_id)
      ?.steps.find((item) => item.id === update.step_id);
    if (step?.state === "running") step.meta.progress = update.progress;
  } else if (update.target === "phase") {
    phase.meta.progress ??= {};
    phase.meta.progress[update.name] = update.progress;
  } else if (phase.meta.initialization?.state === "running") {
    phase.meta.initialization.progress = update.progress;
  }
}

let agentEnabled = false;
let indexRequest: Promise<void> | undefined;
let indexChanged = false;

async function loadLogSessions(): Promise<void> {
  do {
    indexChanged = false;
    try {
      state.agentLogSessions = await requestJson<AgentLogSession[]>("GET", "/api/agent/logs");
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    }
  } while (indexChanged);
  indexRequest = undefined;
}

function refreshAgentLogSessions(): Promise<void> {
  if (!agentEnabled) return Promise.resolve();
  if (indexRequest) indexChanged = true;
  else indexRequest = loadLogSessions();
  return indexRequest;
}

function logSession(classId: string, phase: string, stepId: string) {
  return state.agentLogSessions.find(
    (session) =>
      session.class_id === classId && session.phase === phase && session.step_id === stepId,
  );
}

function handleWs(event: WsEvent): void {
  if (event.type === "agent.log.updated" && event.payload.sessions_changed) {
    void refreshAgentLogSessions();
  }
  if (event.type === "scheduler.updated") {
    state.schedulerState = event.payload;
  } else if (event.type === "scheduler.progress") {
    applySchedulerProgress(state.schedulerState, event.payload);
  }
  if (event.type === "toast") {
    toast(event.payload.message, event.payload.level ?? "info");
  }
}

const activePage = computed(() => state.openPages.find((page) => page.id === state.activePageId));
watch(
  () => {
    const props = activePage.value?.props;
    return props?.sessionId
      ? state.agentLogSessions.find((session) => session.session_id === props.sessionId)?.class_id
      : props?.classId;
  },
  (classId) => {
    if (classId) state.selectedClassId = classId;
  },
);

export const appStore = {
  refreshAgentLogSessions,
  logSession,
  state,
  activePage,
  async loadBootstrap(): Promise<BootstrapResponse> {
    const data = await requestJson<BootstrapResponse>("GET", "/api/bootstrap");
    defaultClassId = data.classes[0]?.class_id ?? "";
    state.schedulerState = data.scheduler;
    agentEnabled = data.plugins.includes("agent");
    if (!state.selectedClassId) state.selectedClassId = defaultClassId;
    return data;
  },
  connectWebSocket(): void {
    if (ws) return;
    ws = new WsClient((connected) => {
      state.connected = connected;
      if (connected) void refreshAgentLogSessions();
    });
    ws.subscribe(handleWs);
    ws.connect();
  },
  disconnectWebSocket(): void {
    ws?.close();
    ws = null;
  },
  initializeNavigation(kinds: readonly string[]): void {
    restoreNavigation = () => {
      restoringNavigation = true;
      const params = new URL(location.href).searchParams;
      let value: OpenPage[] = [];
      try {
        value = JSON.parse(params.get("pages") ?? "[]");
      } catch {
        /* Ignore malformed navigation data. */
      }
      const restored = value.filter(
        (page) =>
          kinds.includes(page.kind) &&
          (page.kind !== "agent-log" || (page.props?.sessionId && page.props.agentId)),
      );
      state.openPages = restored.map((page) =>
        page.kind === "agent-log"
          ? (state.openPages.find((old) => old.id === page.id) ?? page)
          : page,
      );
      const active = params.get("page");
      state.activePageId =
        restored.find((page) => page.id === active)?.id ?? restored.at(-1)?.id ?? "";
      state.selectedClassId = params.get("class") ?? defaultClassId;
      queueMicrotask(() => {
        restoringNavigation = false;
      });
    };
    restoreNavigation();
    window.addEventListener("popstate", restoreNavigation);
    stopNavigation = watch(
      () => [state.openPages, state.activePageId, state.selectedClassId],
      () => {
        if (restoringNavigation) return;
        const url = navigationUrl();
        if (url.href !== location.href) history.pushState(null, "", url);
      },
      { deep: true },
    );
  },
  disposeNavigation(): void {
    stopNavigation?.();
    if (restoreNavigation) window.removeEventListener("popstate", restoreNavigation);
  },
  openPage(page: OpenPage): void {
    const existing = state.openPages.findIndex((candidate) => candidate.id === page.id);
    if (existing >= 0) state.openPages.splice(existing, 1, page);
    else state.openPages.push(page);
    state.activePageId = page.id;
  },
  closePage(pageId: string): void {
    const index = state.openPages.findIndex((page) => page.id === pageId);
    if (index < 0) return;
    state.openPages.splice(index, 1);
    if (state.activePageId === pageId) state.activePageId = state.openPages.at(-1)?.id ?? "";
  },
  setTheme,
  initializeTheme(): void {
    const saved = localStorage.getItem("sjtu-skipper.theme");
    setTheme(saved === "light" || saved === "dark" ? saved : "system");
  },
  toast,
};
