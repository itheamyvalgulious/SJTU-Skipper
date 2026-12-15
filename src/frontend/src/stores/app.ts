import { computed, reactive, watch } from "vue";
import { ApiError, cancelSessionRequests, requestJson } from "../api/client";
import type {
  AgentLogSession,
  AuthSessionResponse,
  BootstrapResponse,
  ClassSummary,
  CourseSummary,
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
import { GENERIC_ERROR_MESSAGE, REMOTE_VIDEO_FAILURE_MESSAGE } from "../core/mediaErrors";
import { clearRegistrations } from "../core/pluginRegistry";

export type ThemeMode = "system" | "light" | "dark";

export interface RecentClassItem {
  classId: string;
  courseId: string;
  title: string;
}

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

export interface DebugErrorItem {
  id: number;
  message: string;
  time: number;
}

const emptyScheduler = (): SchedulerState => ({ pools: [], phase_order: [], phases: [] });

const state = reactive({
  schedulerState: emptyScheduler(),
  agentLogSessions: [] as AgentLogSession[],
  selectedClassId: "",
  selectedCourseId: "",
  classes: [] as ClassSummary[],
  courses: [] as CourseSummary[],
  recentClasses: [] as RecentClassItem[],
  openPages: [] as OpenPage[],
  activePageId: "",
  themeMode: "system" as ThemeMode,
  paletteOpen: false,
  toasts: [] as ToastItem[],
  debugErrors: [] as DebugErrorItem[],
  connected: false,
  user: null as UserInfo | null,
  permissions: new Set<string>(),
  plugins: [] as string[],
  credits: null as CreditBalances | null,
  authenticated: false,
  authRequired: false,
});

function can(permission: string): boolean {
  return state.permissions.has(permission);
}

let allowedKinds: readonly string[] = [];
function navigationPage(value: unknown): OpenPage | undefined {
  if (!value || typeof value !== "object") return;
  const { id, title, kind, props } = value as Partial<OpenPage>;
  if (
    typeof id !== "string" ||
    !id.trim() ||
    typeof title !== "string" ||
    typeof kind !== "string" ||
    !allowedKinds.includes(kind) ||
    !props ||
    typeof props !== "object" ||
    Array.isArray(props)
  )
    return;
  const keys: (keyof OpenPage["props"])[] = [];
  if (kind === "reader") {
    if (
      props.scopeKind !== undefined &&
      props.scopeKind !== "course" &&
      props.scopeKind !== "class"
    )
      return;
    const course = props.scopeKind === "course" || (!props.classId && !!props.courseId);
    if (course && (!can("semester.review.read") || !(props.courseId || props.classId))) return;
    keys.push("classId", "courseId", "scopeKind", "activeKey");
  } else if (kind === "class-player") {
    if (!props.classId) return;
    keys.push("classId", "courseId", "courseTitle");
  } else if (kind === "agent-log") {
    if (!props.sessionId || !props.agentId) return;
    keys.push("sessionId", "agentId");
  }
  const clean: OpenPage["props"] = {};
  for (const key of keys) {
    const item = props[key];
    if (item === undefined) continue;
    if (typeof item !== "string" || (!item.trim() && key !== "courseId" && key !== "courseTitle"))
      return;
    Object.assign(clean, { [key]: item });
  }
  return { id, title, kind, props: clean };
}

let nextToastId = 1;
let ws: WsClient | null = null;
let defaultClassId = "";
let stopNavigation: (() => void) | undefined;
let restoreNavigation: (() => void) | undefined;
let restoringNavigation = false;
function navigationUrl(): URL {
  const url = new URL(location.href);
  url.searchParams.set("pages", JSON.stringify(state.openPages));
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

let nextDebugErrorId = 1;

function logDebugError(message: string): void {
  const text = message.trim();
  if (!text) return;
  if (state.debugErrors.some((item) => item.message === text)) return;
  state.debugErrors.push({ id: nextDebugErrorId++, message: text, time: Date.now() });
  if (state.debugErrors.length > 200) state.debugErrors.splice(0, state.debugErrors.length - 200);
}

function clearDebugErrors(): void {
  state.debugErrors = [];
}

function toast(message: string, level: ToastItem["level"] = "info"): void {
  let shown = message;
  if (level === "error") {
    // Details only ever go to the debug-window error log; the main screen
    // shows a bare error indication (or the fixed remote-video sentence).
    logDebugError(message);
    shown = message.includes(REMOTE_VIDEO_FAILURE_MESSAGE)
      ? REMOTE_VIDEO_FAILURE_MESSAGE
      : GENERIC_ERROR_MESSAGE;
  }
  if (state.toasts.some((item) => item.message === shown && item.level === level)) return;
  const item = { id: nextToastId++, message: shown, level };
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

export function courseName(courseId: string): string {
  const cid = String(courseId || "").trim();
  if (!cid) return "";
  const found = state.courses.find((item) => item.course_id === cid);
  return found?.name || cid;
}

export function scopeDisplayName(
  kind: ScopeInfo["kind"],
  id: string,
  fallbackTitle?: string,
): string {
  if (kind === "course") return courseName(id);
  const knownTitle = state.classes.find((item) => item.class_id === id)?.title;
  if (knownTitle) return knownTitle;
  if (fallbackTitle && fallbackTitle !== id) return fallbackTitle;
  const match = /^(.+)-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$/.exec(id);
  if (match) {
    const [, cid, , month, day, hour, minute] = match;
    if (cid && month && day && hour && minute) {
      return `${courseName(cid)} ${month}-${day} ${hour}:${minute}`;
    }
  }
  return fallbackTitle || id;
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

let bootstrapRequest = 0;
let quotaRequest = 0;
let schedulerRequest = 0;
let indexGeneration = 0;
let agentEnabled = false;
let indexRequest: Promise<void> | undefined;
let indexChanged = false;

async function loadLogSessions(): Promise<void> {
  const current = indexGeneration;
  do {
    indexChanged = false;
    try {
      const sessions = await requestJson<AgentLogSession[]>("GET", "/api/agent/logs");
      if (current !== indexGeneration || !agentEnabled) return;
      state.agentLogSessions = sessions;
    } catch (cause) {
      if (current !== indexGeneration || !agentEnabled) return;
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
  if (can("scheduler.state.read") && event.type === "scheduler.updated") {
    ++schedulerRequest;
    state.schedulerState = event.payload;
  } else if (can("scheduler.state.read") && event.type === "scheduler.progress") {
    ++schedulerRequest;
    applySchedulerProgress(state.schedulerState, event.payload);
  } else if (can("account.quota.read") && event.type === "quota.updated") {
    ++quotaRequest;
    state.credits = event.payload.credits;
  }
  if (event.type === "toast") {
    toast(event.payload.message, event.payload.level ?? "info");
  }
}

function recentStorageKey(uid: string): string {
  return `sjtu-skipper.recent-classes.${uid}`;
}

function loadRecentClasses(uid: string): void {
  if (!uid) {
    state.recentClasses = [];
    return;
  }
  try {
    const raw = localStorage.getItem(recentStorageKey(uid));
    const parsed = raw ? JSON.parse(raw) : [];
    state.recentClasses = Array.isArray(parsed)
      ? parsed
          .filter(
            (item): item is RecentClassItem =>
              Boolean(item) &&
              typeof item.classId === "string" &&
              !!item.classId.trim() &&
              typeof item.title === "string" &&
              typeof item.courseId === "string",
          )
          .slice(0, 5)
      : [];
  } catch {
    state.recentClasses = [];
  }
}

function persistRecentClasses(): void {
  const uid = state.user?.id;
  if (!uid) return;
  try {
    localStorage.setItem(recentStorageKey(uid), JSON.stringify(state.recentClasses.slice(0, 5)));
  } catch {
    /* Ignore storage quota errors. */
  }
}

function recordRecentClass(item: RecentClassItem): void {
  if (!item.classId) return;
  const filtered = state.recentClasses.filter((existing) => existing.classId !== item.classId);
  state.recentClasses = [item, ...filtered].slice(0, 5);
  persistRecentClasses();
}

function removeRecentClasses(classIds: Iterable<string>): void {
  const blocked = new Set(classIds);
  if (!blocked.size) return;
  const next = state.recentClasses.filter((item) => !blocked.has(item.classId));
  if (next.length !== state.recentClasses.length) {
    state.recentClasses = next;
    persistRecentClasses();
  }
}

function selectClass(classId: string, courseId?: string): void {
  state.selectedClassId = classId;
  const course = courseId || state.classes.find((item) => item.class_id === classId)?.course_id;
  state.selectedCourseId = course ?? "";
}

function restoreSelection(params: URLSearchParams): void {
  state.selectedCourseId = "";
  const page = activePage.value;
  const courseReader =
    page?.kind === "reader" &&
    (page.props.scopeKind === "course" || (!page.props.classId && !!page.props.courseId));
  selectClass(
    params.get("class") ?? (courseReader ? undefined : page?.props.classId) ?? defaultClassId,
    params.get("course") ??
      page?.props.courseId ??
      (courseReader ? page?.props.classId : undefined),
  );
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
    () => state.activePageId,
    () => activePage.value?.props.classId,
    () => activePage.value?.props.courseId,
    () => activeSession.value?.class_id,
    () => activeSession.value?.scope_kind,
  ],
  ([, classId, courseId, sessionScope, sessionKind]) => {
    if (restoringNavigation && (!sessionScope || new URL(location.href).searchParams.has("course")))
      return;
    if (activePage.value?.props.scopeKind === "course") {
      state.selectedCourseId = courseId || classId || "";
      return;
    }
    if (sessionScope) {
      if (sessionKind === "course") state.selectedCourseId = sessionScope;
      else selectClass(sessionScope);
    } else if (classId) selectClass(classId, courseId);
    else if (courseId) state.selectedCourseId = courseId;
  },
);

export const appStore = {
  can,
  refreshAgentLogSessions,
  logSession,
  state,
  activePage,
  async loadBootstrap(): Promise<BootstrapResponse | null> {
    const current = ++bootstrapRequest;
    state.authRequired = false;
    try {
      const data = await requestJson<BootstrapResponse>("GET", "/api/bootstrap");
      if (current !== bootstrapRequest) return null;
      if (!data.permissions.includes("account.login")) {
        this.clearSession();
        return null;
      }
      state.permissions = new Set(data.permissions);
      state.plugins = data.plugins;
      state.classes = can("input.course.read") ? data.classes : [];
      state.courses = can("input.course.read") ? (data.courses ?? []) : [];
      defaultClassId = state.classes[0]?.class_id ?? "";
      agentEnabled = data.plugins.includes("agent") && can("agent.log.read");
      state.schedulerState = can("scheduler.state.read") ? data.scheduler : emptyScheduler();
      state.user = data.user;
      if (data.plugins.includes("input") && can("input.course.read") && can("input.media.read")) {
        loadRecentClasses(data.user.id);
      } else state.recentClasses = [];
      state.credits = can("account.quota.read") ? (data.credits ?? null) : null;
      state.authenticated = true;
      return data;
    } catch (error) {
      if (current !== bootstrapRequest) return null;
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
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
    const current = ++bootstrapRequest;
    this.disconnectWebSocket();
    try {
      await requestJson("POST", "/api/auth/logout");
    } catch {
      /* Clear local session regardless of network errors. */
    }
    if (current !== bootstrapRequest) return;
    const url = new URL(location.href);
    for (const key of ["pages", "page", "class", "course"]) url.searchParams.delete(key);
    history.replaceState(null, "", url);
    this.clearSession();
  },
  resetWorkspace(): void {
    this.disposeNavigation();
    cancelSessionRequests();
    clearRegistrations();
    ++indexGeneration;
    ++quotaRequest;
    ++schedulerRequest;
    indexRequest = undefined;
    indexChanged = false;
    state.courses = [];
    state.paletteOpen = false;
    state.toasts = [];
    state.debugErrors = [];
    state.agentLogSessions = [];
    state.openPages = [];
    state.activePageId = "";
    state.selectedClassId = "";
    state.selectedCourseId = "";
  },
  retryConnection() {
    WsClient.scheduleReconnect();
  },
  clearSession(authRequired = true): void {
    ++bootstrapRequest;
    this.disconnectWebSocket();
    this.resetWorkspace();
    this.clearAccess();
    state.user = null;
    state.authenticated = false;
    state.authRequired = authRequired;
  },
  clearAccess(): void {
    state.permissions.clear();
    state.plugins = [];
    agentEnabled = false;
    state.classes = [];
    state.courses = [];
    state.recentClasses = [];
    defaultClassId = "";
    state.credits = null;
    state.schedulerState = emptyScheduler();
  },
  async refreshQuota(): Promise<void> {
    if (!can("account.quota.read")) return;
    const current = ++quotaRequest;
    try {
      const credits = await requestJson<CreditBalances>("GET", "/api/quota");
      if (current === quotaRequest && can("account.quota.read")) state.credits = credits;
    } catch {
      /* Ignore transient refresh failures. */
    }
  },
  async refreshScheduler(): Promise<void> {
    if (!can("scheduler.state.read")) return;
    const current = ++schedulerRequest;
    const scheduler = await requestJson<SchedulerState>("GET", "/api/scheduler/state");
    if (current === schedulerRequest && can("scheduler.state.read"))
      state.schedulerState = scheduler;
  },
  connectWebSocket(onAccountChange: (invalidated: boolean) => void): void {
    if (ws) return;
    ws = new WsClient((connected) => {
      state.connected = connected;
      if (connected) void refreshAgentLogSessions();
    }, onAccountChange);
    ws.subscribe(handleWs);
    ws.connect();
  },
  disconnectWebSocket(): void {
    ws?.close();
    ws = null;
  },
  initializeNavigation(kinds: readonly string[]): void {
    this.disposeNavigation();
    allowedKinds = kinds;
    restoreNavigation = () => {
      restoringNavigation = true;
      const owner = history.state?.userId;
      const params =
        owner && owner !== state.user?.id
          ? new URLSearchParams()
          : new URL(location.href).searchParams;
      let value: unknown;
      try {
        value = JSON.parse(params.get("pages") ?? "[]");
      } catch {
        value = null;
      }
      let clean = (owner && owner !== state.user?.id) || !Array.isArray(value);
      const restored: OpenPage[] = [];
      const ids = new Set<string>();
      for (const item of Array.isArray(value) ? value : []) {
        const page = navigationPage(item);
        if (!page || ids.has(page.id)) {
          clean = true;
          continue;
        }
        ids.add(page.id);
        if (
          Object.keys(item).length !== 4 ||
          Object.keys(item.props).length !== Object.keys(page.props).length
        )
          clean = true;
        const existing =
          page.kind === "agent-log" &&
          state.openPages.find(
            (old) =>
              old.kind === page.kind &&
              old.id === page.id &&
              old.props.sessionId === page.props.sessionId &&
              old.props.agentId === page.props.agentId,
          );
        restored.push(existing || page);
      }
      state.openPages = restored;
      const active = params.get("page");
      state.activePageId =
        restored.find((page) => page.id === active)?.id ?? restored.at(-1)?.id ?? "";
      restoreSelection(params);
      if (active !== null && active !== state.activePageId) clean = true;
      if (clean || owner !== state.user?.id) {
        history.replaceState(
          { userId: state.user?.id },
          "",
          clean ? navigationUrl() : location.href,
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
    restoringNavigation = false;
    allowedKinds = [];
    stopNavigation = undefined;
    if (restoreNavigation) {
      window.removeEventListener("popstate", restoreNavigation);
      restoreNavigation = undefined;
    }
  },
  selectClass,
  recordRecentClass,
  removeRecentClasses,
  selectCourse(courseId: string): void {
    state.selectedCourseId = courseId;
  },
  registerCourses(items: readonly CourseSummary[]): void {
    const next = [...state.courses];
    for (const item of items) {
      const cid = String(item.course_id || "").trim();
      if (!cid) continue;
      const name = String(item.name || "").trim() || cid;
      const idx = next.findIndex((existing) => existing.course_id === cid);
      if (idx < 0) {
        next.push({ course_id: cid, name });
      } else {
        const current = next[idx];
        if (current && (!current.name || current.name === cid) && name !== cid) {
          next[idx] = { course_id: cid, name };
        }
      }
    }
    state.courses = next;
  },
  openPage(input: OpenPage): void {
    const page = navigationPage(input);
    if (!page) return;
    const existing = state.openPages.findIndex((candidate) => candidate.id === page.id);
    if (existing >= 0) {
      const old = state.openPages[existing];
      if (old?.kind === "agent-log" && page.kind === old.kind) Object.assign(old, page);
      else state.openPages.splice(existing, 1, page);
    } else state.openPages.push(page);
    state.activePageId = page.id;
    if (page.kind === "class-player" && page.props.classId) {
      recordRecentClass({
        classId: page.props.classId,
        courseId:
          page.props.courseId ||
          state.classes.find((item) => item.class_id === page.props.classId)?.course_id ||
          "",
        title: page.title || page.props.classId,
      });
    }
  },
  closePage(pageId: string): void {
    const index = state.openPages.findIndex((page) => page.id === pageId);
    if (index < 0) return;
    state.openPages.splice(index, 1);
    if (state.activePageId === pageId) state.activePageId = state.openPages.at(-1)?.id ?? "";
  },
  closePagesToRight(pageId: string): void {
    const index = state.openPages.findIndex((page) => page.id === pageId);
    if (index < 0 || index >= state.openPages.length - 1) return;
    state.openPages.splice(index + 1);
    if (!state.openPages.some((page) => page.id === state.activePageId)) {
      state.activePageId = state.openPages[index]?.id ?? state.openPages.at(-1)?.id ?? "";
    }
  },
  closeAllPages(): void {
    if (!state.openPages.length) return;
    state.openPages = [];
    state.activePageId = "";
  },
  setTheme,
  logDebugError,
  clearDebugErrors,
  initializeTheme(): void {
    const saved = localStorage.getItem("sjtu-skipper.theme");
    setTheme(saved === "light" || saved === "dark" ? saved : "system");
  },
  toast,
};
