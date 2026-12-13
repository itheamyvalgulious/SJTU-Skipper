import { type Component, shallowReactive } from "vue";

export type SidebarSide = "left" | "right";

interface ClassPanelRegistration {
  id: string;
  component: Component;
}

export interface TabRegistration {
  id: string;
  title: string;
  side: SidebarSide;
  order?: number;
  component?: Component;
}

export interface PageRegistration {
  id: string;
  title: string;
  icon: Component;
  component: Component;
  menu?: "course" | "view" | "debug";
}

export interface CommandRegistration {
  id: string;
  title: string;
  icon: Component;
  description: string;
  run: () => void | Promise<void>;
}

export interface SelectionContext {
  text: string;
  before: string;
  after: string;
  classId: string;
  targetPath: string;
  parentQaId?: string;
}

export interface SelectionActionRegistration {
  id: string;
  title: string;
  run: (context: SelectionContext) => void | Promise<void>;
}

export interface SettingsSectionRegistration {
  id: string;
  title: string;
  component: Component;
}

export interface FrontendPluginContext {
  registerClassPanel(panel: ClassPanelRegistration): void;
  registerTab(tab: TabRegistration): void;
  registerPage(page: PageRegistration): void;
  registerCommand(command: CommandRegistration): void;
  registerSelectionAction(action: SelectionActionRegistration): void;
  registerSettingsSection(section: SettingsSectionRegistration): void;
}

export interface FrontendPlugin {
  id: string;
  setup(context: FrontendPluginContext): void;
}

export const tabs = shallowReactive<TabRegistration[]>([]);
export const classPanels = shallowReactive<ClassPanelRegistration[]>([]);
export const pages = shallowReactive<PageRegistration[]>([]);
export const commands = shallowReactive<CommandRegistration[]>([]);
export const selectionActions = shallowReactive<SelectionActionRegistration[]>([]);
export const settingsSections = shallowReactive<SettingsSectionRegistration[]>([]);

const pluginLoaders: Record<string, () => Promise<{ default: FrontendPlugin }>> = {
  scheduler: () => import("../plugins/scheduler"),
  input: () => import("../plugins/input"),
  prepare: () => import("../plugins/prepare"),
  notes: () => import("../plugins/notes"),
  semester: () => import("../plugins/semester"),
  reader: () => import("../plugins/reader"),
  ask: () => import("../plugins/ask"),
  agent: () => import("../plugins/agent"),
  stt: () => import("../plugins/stt"),
  "manim-video": () => import("../plugins/manim"),
  vlm: () => import("../plugins/vlm"),
  settings: () => import("../plugins/settings"),
  "server-admin": () => import("../plugins/admin"),
  llm: () => import("../plugins/llm"),
  learning: () => import("../plugins/learning"),
  preference: () => import("../plugins/preference"),
};

const context: FrontendPluginContext = {
  registerClassPanel: (panel) => classPanels.push(panel),
  registerTab: (tab) => tabs.push(tab),
  registerPage: (page) => pages.push(page),
  registerCommand: (command) => commands.push(command),
  registerSelectionAction: (action) => selectionActions.push(action),
  registerSettingsSection: (section) => settingsSections.push(section),
};

export async function mountEnabledPlugins(enabledIds: readonly string[]): Promise<void> {
  tabs.length = 0;
  classPanels.length = 0;
  pages.length = 0;
  commands.length = 0;
  selectionActions.length = 0;
  settingsSections.length = 0;
  for (const id of enabledIds) {
    const load = pluginLoaders[id];
    if (!load) continue;
    const module = await load();
    if (module.default.id !== id) throw new Error(`Frontend plugin ID mismatch: ${id}`);
    module.default.setup(context);
  }
  tabs.sort((left, right) => (left.order ?? 0) - (right.order ?? 0));
}
