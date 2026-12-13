import { computed, reactive, watch } from "vue";
import { ApiError, requestJson } from "../api/client";
import type {
  AuthSessionResponse,
  BootstrapResponse,
  ClassSummary,
  CreditBalances,
  EmailCodeResponse,
  PhaseDetail,
  SchedulerProgress,
  SchedulerState,
  UserInfo,
  WsEvent,
} from "../api/schemas";
import { WsClient } from "../api/ws";

export type ThemeMode = "system" | "light" | "dark";

export interface OpenPage {
  id: string;
  title: string;
  kind: string;
  props: {
    classId?: string;
    courseId?: string;
    courseTitle?: string;
    scopeKind?: "class" | "course";
    activeKey?: string;
    phase?: string;
    stepId?: string;
  };
}

export interface ToastItem {
  id: number;
  message: string;
  level: "info" | "error";
}

const emptyScheduler = (): SchedulerState => ({ pools: [], phase_order: [], phases: [] });

const state = reactive({
  schedulerState: emptyScheduler(),
  selectedClassId: "",
  selectedCourseId: "",
  classes: [] as ClassSummary[],
  openPages: [] as OpenPage[],
  activePageId: "",
  themeMode: "system" as ThemeMode,
  paletteOpen: false,
  toasts: [] as ToastItem[],
  connected: false,
  user: null as UserInfo | null,
  credits: { stt: 0, llm: 0 } as CreditBalances,
  authenticated: false,
  authRequired: false,
});

let nextToastId = 1;
let ws: WsClient | null = null;
let defaultClassId = "";
let stopNavigation: (() => void) | undefined;
let restoreNavigation: (() => void) | undefined;
let restoringNavigation = false;

function navigationUrl(): URL {
  const url = new URL(location.href);
  const pages = state.openPages.map((page) => ({
    ...page,
    props: Object.fromEntries(
      Object.entries(page.props).filter(([key]) =>
        [
          "classId",
          "courseId",
          "courseTitle",
          "scopeKind",
          "activeKey",
          "phase",
          "stepId",
        ].includes(key),
      ),
    ),
  }));
  url.searchParams.set("pages", JSON.stringify(pages));
  if (state.activePageId) url.searchParams.set("page", state.activePageId);
  else url.searchParams.delete("page");
  if (state.selectedClassId) url.searchParams.set("class", state.selectedClassId);
  else url.searchParams.delete("class");
  return url;
}

function applyTheme(mode: ThemeMode): void {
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

function matchesPhase(phase: PhaseDetail, update: SchedulerProgress): boolean {
  if (phase.phase !== update.phase) return false;
  if (update.scope && phase.scope) {
    return phase.scope.kind === update.scope.kind && phase.scope.id === update.scope.id;
  }
  if (update.course_id && phase.course_id) {
    return phase.course_id === update.course_id;
  }
  return phase.class_id === update.class_id;
}

function applySchedulerProgress(scheduler: SchedulerState, update: SchedulerProgress): void {
  const phase = scheduler.phases.find((item) => matchesPhase(item, update));
  if (!phase || phase.state === "completed" || phase.meta.cancelled) return;
  if (update.target === "step") {
    const step = phase.groups
      .find((group) => group.id === update.group_id)
      ?.steps.find((item) => item.id === update.step_id);
    if (step?.state === "running") {
      step.meta.progress = update.progress;
      if (phase.meta.pipeline) {
        const pNode = phase.meta.pipeline.find((n) => n.id === update.group_id || n.id === update.step_id);
        if (pNode) {
          pNode.completed = update.progress.completed;
          pNode.total = update.progress.total ?? null;
        }
      }
    }
  } else if (update.target === "phase") {
    phase.meta.progress ??= {};
    phase.meta.progress[update.name] = update.progress;
  } else if (phase.meta.initialization?.state === "running") {
    phase.meta.initialization.progress = update.progress;
  }
}

function handleWs(event: WsEvent): void {
  if (event.type === "scheduler.updated") {
    state.schedulerState = event.payload;
  } else if (event.type === "scheduler.progress") {
    applySchedulerProgress(state.schedulerState, event.payload);
  } else if (event.type === "quota.updated") {
    state.credits = event.payload.credits;
  }
  if (event.type === "toast") {
    toast(event.payload.message, event.payload.level ?? "info");
  }
}

export const appStore = {
  state,
  activePage: computed(
    () => state.openPages.find((page) => page.id === state.activePageId) ?? null,
  ),
  async loadBootstrap(): Promise<BootstrapResponse | null> {
    try {
      const data = await requestJson<BootstrapResponse>("GET", "/api/bootstrap");
      state.classes = data.classes ?? [];
      defaultClassId = data.classes[0]?.class_id ?? "";
      const defaultCourseId = data.classes.find((c) => c.course_id)?.course_id ?? "";
      state.schedulerState = data.scheduler;
      state.user = data.user ?? null;
      state.credits = data.credits ?? { stt: 0, llm: 0 };
      state.authenticated = true;
      state.authRequired = false;
      if (!state.selectedClassId) state.selectedClassId = defaultClassId;
      if (!state.selectedCourseId && defaultCourseId) state.selectedCourseId = defaultCourseId;
      return data;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        state.authenticated = false;
        state.authRequired = true;
        state.user = null;
        return null;
      }
      throw error;
    }
  },
  async login(canvasToken: string, canvasBaseUrl = ""): Promise<AuthSessionResponse> {
    const result = await requestJson<AuthSessionResponse>("POST", "/api/auth/login", {
      canvas_token: canvasToken,
      canvas_base_url: canvasBaseUrl,
    });
    state.user = result.user;
    state.credits = result.credits;
    state.authenticated = true;
    state.authRequired = false;
    return result;
  },
  async sendEmailCode(email: string): Promise<EmailCodeResponse> {
    return await requestJson<EmailCodeResponse>("POST", "/api/auth/email/send-code", {
      email,
    });
  },
  async loginWithEmail(email: string, code: string): Promise<AuthSessionResponse> {
    const result = await requestJson<AuthSessionResponse>("POST", "/api/auth/email/login", {
      email,
      code,
    });
    state.user = result.user;
    state.credits = result.credits;
    state.authenticated = true;
    state.authRequired = false;
    return result;
  },
  async logout(): Promise<void> {
    try {
      await requestJson("POST", "/api/auth/logout");
    } catch {
      /* Clear local session regardless of network errors. */
    }
    this.disconnectWebSocket();
    this.disposeNavigation();
    state.user = null;
    state.credits = { stt: 0, llm: 0 };
    state.schedulerState = emptyScheduler();
    state.openPages = [];
    state.activePageId = "";
    state.selectedClassId = "";
    state.selectedCourseId = "";
    state.authenticated = false;
    state.authRequired = true;
  },
  async refreshQuota(): Promise<void> {
    if (!state.authenticated) return;
    try {
      state.credits = await requestJson<CreditBalances>("GET", "/api/quota");
    } catch {
      /* Ignore transient refresh failures. */
    }
  },
  connectWebSocket(): void {
    if (ws) return;
    ws = new WsClient((connected) => {
      state.connected = connected;
    });
    ws.subscribe(handleWs);
    ws.connect();
  },
  disconnectWebSocket(): void {
    ws?.close();
    ws = null;
  },
  initializeNavigation(kinds: readonly string[]): void {
    this.disposeNavigation();
    restoreNavigation = () => {
      restoringNavigation = true;
      const params = new URL(location.href).searchParams;
      let value: OpenPage[] = [];
      try {
        value = JSON.parse(params.get("pages") ?? "[]");
      } catch {
        /* Ignore malformed navigation data. */
      }
      const restored = value.filter((page) => kinds.includes(page.kind));
      state.openPages = restored;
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
    stopNavigation = undefined;
    if (restoreNavigation) {
      window.removeEventListener("popstate", restoreNavigation);
      restoreNavigation = undefined;
    }
  },
  selectClass(classId: string): void {
    state.selectedClassId = classId;
    const matched = state.classes.find((c) => c.class_id === classId);
    if (matched?.course_id) state.selectedCourseId = matched.course_id;
  },
  selectCourse(courseId: string): void {
    state.selectedCourseId = courseId;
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
  setTheme(mode: ThemeMode): void {
    state.themeMode = mode;
    applyTheme(mode);
  },
  initializeTheme(): void {
    const saved = localStorage.getItem("sjtu-skipper.theme");
    const mode: ThemeMode = saved === "light" || saved === "dark" ? saved : "system";
    state.themeMode = mode;
    applyTheme(mode);
  },
  toast,
};
