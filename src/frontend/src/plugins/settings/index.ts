import { Settings } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import SettingsPage from "./SettingsPage.vue";

const plugin: FrontendPlugin = {
  id: "settings",
  setup(context) {
    context.registerPage({
      id: "settings",
      title: "应用设置",
      icon: Settings,
      component: SettingsPage,
      menu: "settings",
    });
    context.registerCommand({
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
