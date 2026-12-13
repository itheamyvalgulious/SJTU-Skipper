import { Play } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import ClassTab from "./ClassTab.vue";
import ManualPlayPage from "./ManualPlayPage.vue";
import PrepareStatus from "./PrepareStatus.vue";

const plugin: FrontendPlugin = {
  id: "prepare",
  setup(context) {
    context.registerClassPanel({ id: "prepare", component: PrepareStatus });
    context.registerTab({
      id: "prepare-classes",
      title: "课次",
      side: "right",
      order: 10,
      component: ClassTab,
    });
    context.registerPage({
      id: "manual-play",
      title: "手动播放",
      icon: Play,
      component: ManualPlayPage,
      menu: "course",
    });
    context.registerCommand({
      id: "prepare.manual",
      title: "手动播放",
      icon: Play,
      description: "从文件或 URL 打开媒体来源．",
      run: () =>
        appStore.openPage({ id: "manual-play", title: "手动播放", kind: "manual-play", props: {} }),
    });
  },
};

export default plugin;
