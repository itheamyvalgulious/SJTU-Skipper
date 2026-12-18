import { ScrollText } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const DebugLogPage = defineAsyncComponent(() => import("./DebugLogPage.vue"));

const plugin: FrontendPlugin = {
  id: "debug",
  setup(context) {
    context.registerPage({
      permissions: ["account.login"],
      id: "error-log",
      title: "错误日志",
      icon: ScrollText,
      component: DebugLogPage,
      menu: "debug",
    });
    context.registerCommand({
      permissions: ["account.login"],
      id: "debug.error-log",
      title: "打开错误日志",
      icon: ScrollText,
      description: "查看汇聚到调试窗口的全部错误详情．",
      run: () =>
        appStore.openPage({ id: "error-log", title: "错误日志", kind: "error-log", props: {} }),
    });
  },
};

export default plugin;
