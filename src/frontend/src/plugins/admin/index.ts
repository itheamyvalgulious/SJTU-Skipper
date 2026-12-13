import { Shield } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import ServerAdminPage from "./ServerAdminPage.vue";

const plugin: FrontendPlugin = {
  id: "server-admin",
  setup(context) {
    context.registerPage({
      id: "server-admin",
      title: "服务端管理",
      icon: Shield,
      component: ServerAdminPage,
      menu: "view",
    });
    context.registerCommand({
      id: "server-admin.open",
      title: "打开服务端管理",
      icon: Shield,
      description: "使用独立管理员账号管理服务端配额、平台默认模型与全局配置。",
      run: () =>
        appStore.openPage({
          id: "server-admin",
          title: "服务端管理",
          kind: "server-admin",
          props: {},
        }),
    });
  },
};

export default plugin;
