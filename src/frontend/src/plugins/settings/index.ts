import { Settings, Shield } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const SystemSettingsPage = defineAsyncComponent(() => import("../admin/SystemSettingsPage.vue"));
const PersonalSettingsPage = defineAsyncComponent(() => import("./PersonalSettingsPage.vue"));

const plugin: FrontendPlugin = {
  id: "settings",
  setup(context) {
    context.registerPage({
      permissions: ["admin.panel.open"],
      id: "system-settings",
      title: "系统设置",
      icon: Shield,
      component: SystemSettingsPage,
      menu: "settings",
    });
    context.registerCommand({
      permissions: ["admin.panel.open"],
      id: "system-settings.open",
      title: "打开系统设置",
      icon: Shield,
      description: "管理服务端配置、用户和角色权限．",
      run: () =>
        appStore.openPage({
          id: "system-settings",
          title: "系统设置",
          kind: "system-settings",
          props: {},
        }),
    });
    context.registerPage({
      permissions: ["settings.personal.read"],
      id: "personal-settings",
      title: "个人设置",
      icon: Settings,
      component: PersonalSettingsPage,
      menu: "settings",
    });
    context.registerCommand({
      permissions: ["settings.personal.read"],
      id: "personal-settings.open",
      title: "打开个人设置",
      icon: Settings,
      description: "配置媒体来源、模型和处理选项．",
      run: () =>
        appStore.openPage({
          id: "personal-settings",
          title: "个人设置",
          kind: "personal-settings",
          props: {},
        }),
    });
  },
};
export default plugin;
