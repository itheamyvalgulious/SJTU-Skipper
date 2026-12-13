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
      title: "远程 URL 视频",
      icon: Play,
      component: ManualPlayPage,
    });
    context.registerCommand({
      id: "prepare.manual",
      title: "远程 URL 视频",
      icon: Play,
      description: "从远程 URL 或媒体地址打开课程视频．",
      run: () =>
        appStore.openPage({
          id: "manual-play",
          title: "远程 URL 视频",
          kind: "manual-play",
          props: {},
        }),
    });
  },
};

export default plugin;
