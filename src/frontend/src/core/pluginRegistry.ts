import { type Component, shallowReactive } from "vue";

export type SidebarSide = "left" | "right";

interface Registration {
  permissions: readonly string[];
}

interface ClassPanelRegistration extends Registration {
  id: string;
  component: Component;
}

export interface TabRegistration extends Registration {
  id: string;
  title: string;
  side: SidebarSide;
  order?: number;
  component?: Component;
}

export interface PageRegistration extends Registration {
  id: string;
  title: string;
  icon: Component;
  component: Component;
  menu?: "course" | "view" | "settings" | "debug";
}

export interface CommandRegistration extends Registration {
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

export interface SelectionActionRegistration extends Registration {
  id: string;
  title: string;
  run: (context: SelectionContext) => void | Promise<void>;
}

export interface SettingsSectionRegistration extends Registration {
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
  debug: () => import("../plugins/debug"),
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
  llm: () => import("../plugins/llm"),
  learning: () => import("../plugins/learning"),
  preference: () => import("../plugins/preference"),
};

let generation = 0;

export function clearRegistrations(): void {
  ++generation;
  tabs.length = 0;
  classPanels.length = 0;
  pages.length = 0;
  commands.length = 0;
  selectionActions.length = 0;
  settingsSections.length = 0;
}

export async function mountEnabledPlugins(
  enabledIds: readonly string[],
  can: (permission: string) => boolean,
): Promise<void> {
  clearRegistrations();
  const current = generation;
  function register<T extends Registration>(items: T[]) {
    return (item: T) => {
      if (current === generation && item.permissions.length && item.permissions.every(can)) {
        items.push(item);
      }
    };
  }
  const context: FrontendPluginContext = {
    registerClassPanel: register(classPanels),
    registerTab: register(tabs),
    registerPage: register(pages),
    registerCommand: register(commands),
    registerSelectionAction: register(selectionActions),
    registerSettingsSection: register(settingsSections),
  };
  try {
    const loaders = [...new Set(enabledIds)]
      .filter((id) => Object.hasOwn(pluginLoaders, id) && Boolean(pluginLoaders[id]))
      .map(async (id) => {
        const load = pluginLoaders[id]!;
        return [id, await load()] as const;
      });
    const modules = await Promise.all(loaders);
    if (current !== generation) return;
    for (const [id, module] of modules) {
      if (module.default.id !== id) throw new Error(`Frontend plugin ID mismatch: ${id}`);
      module.default.setup(context);
    }
    tabs.sort((left, right) => (left.order ?? 0) - (right.order ?? 0));
  } catch (cause) {
    if (current !== generation) return;
    clearRegistrations();
    throw cause;
  }
}
