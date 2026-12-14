import { Settings, Shield } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import ServerAdminPage from "../admin/ServerAdminPage.vue";
import SettingsPage from "./SettingsPage.vue";

const plugin: FrontendPlugin = {
  id: "settings",
  setup(context) {
    context.registerPage({
      permissions: ["admin.panel.open"],
      id: "admin",
      title: "全站管理",
      icon: Shield,
      component: ServerAdminPage,
      menu: "settings",
    });
    context.registerCommand({
      permissions: ["admin.panel.open"],
      id: "admin.open",
      title: "打开全站管理",
      icon: Shield,
      description: "管理服务端配置、用户和角色权限．",
      run: () => appStore.openPage({ id: "admin", title: "全站管理", kind: "admin", props: {} }),
    });
    context.registerPage({
      permissions: ["settings.personal.read"],
      id: "settings",
      title: "应用设置",
      icon: Settings,
      component: SettingsPage,
      menu: "settings",
    });
    context.registerCommand({
      permissions: ["settings.personal.read"],
      id: "settings.open",
      title: "打开应用设置",
      icon: Settings,
      description: "配置媒体来源、模型和处理选项．",
      run: () =>
        appStore.openPage({ id: "settings", title: "应用设置", kind: "settings", props: {} }),
    });
  },
};
export default plugin;
