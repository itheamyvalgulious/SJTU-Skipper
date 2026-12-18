import { Play } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const ClassTab = defineAsyncComponent(() => import("./ClassTab.vue"));
const ManualPlayPage = defineAsyncComponent(() => import("./ManualPlayPage.vue"));
const PrepareStatus = defineAsyncComponent(() => import("./PrepareStatus.vue"));

const plugin: FrontendPlugin = {
  id: "prepare",
  setup(context) {
    context.registerClassPanel({
      permissions: ["scheduler.state.read"],
      id: "prepare",
      component: PrepareStatus,
    });
    context.registerTab({
      permissions: ["input.course.read"],
      id: "prepare-classes",
      title: "课次",
      side: "right",
      order: 10,
      component: ClassTab,
    });
    context.registerPage({
      permissions: ["prepare.source.add", "prepare.run"],
      id: "manual-play",
      title: "远程 URL 视频",
      icon: Play,
      component: ManualPlayPage,
    });
    context.registerCommand({
      permissions: ["prepare.source.add", "prepare.run"],
      id: "prepare.manual",
      title: "远程 URL 视频",
      icon: Play,
      description: "从 HTTP 或 HTTPS 地址打开课次视频．",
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
