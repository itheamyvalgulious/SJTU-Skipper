import { computed, reactive, watch } from "vue";
import { ApiError, cancelSessionRequests, requestJson } from "../api/client";
import type {
  AgentLogSession,
  AuthSessionResponse,
  BootstrapResponse,
  ClassSummary,
  CreditBalances,
  EmailCodeResponse,
  PhaseKey,
  SchedulerProgress,
  SchedulerState,
  ScopeInfo,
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
    scopeKind?: ScopeInfo["kind"];
    activeKey?: string;
    sessionId?: string;
    agentId?: string;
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
  agentLogSessions: [] as AgentLogSession[],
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
const navigationProps: Record<keyof OpenPage["props"], true> = {
  classId: true,
  courseId: true,
  courseTitle: true,
  scopeKind: true,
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
  if (state.selectedCourseId) url.searchParams.set("course", state.selectedCourseId);
  else url.searchParams.delete("course");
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

export function phaseKind(key: PhaseKey): ScopeInfo["kind"] {
  return key.scope.kind;
}

export function phaseId(key: PhaseKey): string {
  return key.scope.id;
}

export function matchesPhase(phase: PhaseKey, key: PhaseKey): boolean {
  return (
    phase.phase === key.phase &&
    phase.user_id === key.user_id &&
    phaseKind(phase) === phaseKind(key) &&
    phaseId(phase) === phaseId(key)
  );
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
    }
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
  const user = state.user;
  do {
    indexChanged = false;
    try {
      const sessions = await requestJson<AgentLogSession[]>("GET", "/api/agent/logs");
      if (user !== state.user || !agentEnabled) return;
      state.agentLogSessions = sessions;
    } catch (cause) {
      if (user !== state.user || !agentEnabled) return;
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

function logSession(
  scopeId: string,
  phase: string,
  stepId: string,
  kind: ScopeInfo["kind"] = "class",
) {
  return state.agentLogSessions.find(
    (session) =>
      (session.scope_kind ?? "class") === kind &&
      session.class_id === scopeId &&
      session.phase === phase &&
      session.step_id === stepId,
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
  } else if (event.type === "quota.updated") {
    state.credits = event.payload.credits;
  }
  if (event.type === "toast") {
    toast(event.payload.message, event.payload.level ?? "info");
  }
}

function selectClass(classId: string, courseId?: string): void {
  state.selectedClassId = classId;
  const course = courseId || state.classes.find((item) => item.class_id === classId)?.course_id;
  if (course) state.selectedCourseId = course;
}

function restoreSelection(params: URLSearchParams): void {
  state.selectedCourseId = "";
  selectClass(params.get("class") ?? defaultClassId, params.get("course") ?? undefined);
  if (!state.selectedCourseId) {
    state.selectedCourseId = state.classes.find((item) => item.course_id)?.course_id ?? "";
  }
}

const activePage = computed(() => state.openPages.find((page) => page.id === state.activePageId));
const activeSession = computed(() => {
  const id = activePage.value?.props.sessionId;
  return id ? state.agentLogSessions.find((session) => session.session_id === id) : undefined;
});
watch(
  [
    () => activePage.value?.props.classId,
    () => activePage.value?.props.courseId,
    () => activeSession.value?.class_id,
    () => activeSession.value?.scope_kind,
  ],
  ([classId, courseId, sessionScope, sessionKind]) => {
    if (restoringNavigation && new URL(location.href).searchParams.has("course")) return;
    if (sessionScope) {
      if (sessionKind === "course") state.selectedCourseId = sessionScope;
      else selectClass(sessionScope);
    } else if (classId) selectClass(classId, courseId);
    else if (courseId) state.selectedCourseId = courseId;
  },
);

export const appStore = {
  refreshAgentLogSessions,
  logSession,
  state,
  activePage,
  async loadBootstrap(): Promise<BootstrapResponse | null> {
    state.authRequired = false;
    try {
      const data = await requestJson<BootstrapResponse>("GET", "/api/bootstrap");
      state.classes = data.classes;
      defaultClassId = data.classes[0]?.class_id ?? "";
      agentEnabled = data.plugins.includes("agent");
      state.schedulerState = data.scheduler;
      state.user = data.user ?? null;
      state.credits = data.credits ?? { stt: 0, llm: 0 };
      state.authenticated = true;
      return data;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        if (!state.authRequired) this.clearSession();
        return null;
      }
      throw error;
    }
  },
  login(canvasToken: string, canvasBaseUrl = ""): Promise<AuthSessionResponse> {
    return requestJson<AuthSessionResponse>("POST", "/api/auth/login", {
      canvas_token: canvasToken,
      canvas_base_url: canvasBaseUrl,
    });
  },
  sendEmailCode(email: string): Promise<EmailCodeResponse> {
    return requestJson<EmailCodeResponse>("POST", "/api/auth/email/send-code", {
      email,
    });
  },
  loginWithEmail(email: string, code: string): Promise<AuthSessionResponse> {
    return requestJson<AuthSessionResponse>("POST", "/api/auth/email/login", {
      email,
      code,
    });
  },
  async logout(): Promise<void> {
    try {
      await requestJson("POST", "/api/auth/logout");
    } catch {
      /* Clear local session regardless of network errors. */
    }
    const url = new URL(location.href);
    for (const key of ["pages", "page", "class", "course"]) url.searchParams.delete(key);
    history.replaceState(null, "", url);
    this.clearSession();
  },
  clearSession(authRequired = true): void {
    this.disconnectWebSocket();
    this.disposeNavigation();
    cancelSessionRequests();
    agentEnabled = false;
    indexRequest = undefined;
    indexChanged = false;
    state.agentLogSessions = [];
    state.classes = [];
    defaultClassId = "";
    state.paletteOpen = false;
    state.toasts = [];
    state.user = null;
    state.credits = { stt: 0, llm: 0 };
    state.schedulerState = emptyScheduler();
    state.openPages = [];
    state.activePageId = "";
    state.selectedClassId = "";
    state.selectedCourseId = "";
    state.authenticated = false;
    state.authRequired = authRequired;
  },
  async refreshQuota(): Promise<void> {
    if (!state.authenticated) return;
    try {
      state.credits = await requestJson<CreditBalances>("GET", "/api/quota");
    } catch {
      /* Ignore transient refresh failures. */
    }
  },
  connectWebSocket(onAccountChange: () => void): void {
    if (ws) return;
    ws = new WsClient(
      (connected) => {
        state.connected = connected;
        if (connected) void refreshAgentLogSessions();
      },
      (userId) => {
        if (userId === state.user?.id) return true;
        this.clearSession(false);
        onAccountChange();
        return false;
      },
    );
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
      const owner = history.state?.userId;
      const params =
        owner && owner !== state.user?.id
          ? new URLSearchParams()
          : new URL(location.href).searchParams;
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
      restoreSelection(params);
      if (owner !== state.user?.id) {
        history.replaceState(
          { userId: state.user?.id },
          "",
          owner ? navigationUrl() : location.href,
        );
      }
      queueMicrotask(() => {
        restoringNavigation = false;
      });
    };
    restoreNavigation();
    window.addEventListener("popstate", restoreNavigation);
    stopNavigation = watch(
      () => [state.openPages, state.activePageId, state.selectedClassId, state.selectedCourseId],
      () => {
        if (restoringNavigation) return;
        const url = navigationUrl();
        if (url.href !== location.href) history.pushState({ userId: state.user?.id }, "", url);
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
  selectClass,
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
  setTheme,
  initializeTheme(): void {
    const saved = localStorage.getItem("sjtu-skipper.theme");
    setTheme(saved === "light" || saved === "dark" ? saved : "system");
  },
  toast,
};
