import { GraduationCap } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import LearningPage from "./LearningPage.vue";

const plugin: FrontendPlugin = {
  id: "learning",
  setup(context) {
    context.registerPage({
      id: "learning",
      title: "学情",
      icon: GraduationCap,
      component: LearningPage,
      menu: "personalize",
    });
    context.registerCommand({
      id: "learning.open",
      title: "打开学情",
      icon: GraduationCap,
      description: "查看与管理知识点掌握情况．",
      run: () =>
        appStore.openPage({
          id: "learning",
          title: "学情",
          kind: "learning",
          props: {},
        }),
    });
  },
};
export default plugin;
