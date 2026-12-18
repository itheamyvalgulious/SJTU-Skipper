import { SlidersHorizontal } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const PreferencePage = defineAsyncComponent(() => import("./PreferencePage.vue"));

const plugin: FrontendPlugin = {
  id: "preference",
  setup(context) {
    context.registerPage({
      permissions: ["preference.entry.read"],
      id: "preference",
      title: "偏好",
      icon: SlidersHorizontal,
      component: PreferencePage,
      menu: "settings",
    });
    context.registerCommand({
      permissions: ["preference.entry.read"],
      id: "preference.open",
      title: "打开偏好",
      icon: SlidersHorizontal,
      description: "查看与管理笔记和问答偏好．",
      run: () =>
        appStore.openPage({
          id: "preference",
          title: "偏好",
          kind: "preference",
          props: {},
        }),
    });
  },
};
export default plugin;
