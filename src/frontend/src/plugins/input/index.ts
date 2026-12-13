import { Play, RefreshCw } from "@lucide/vue";
import ClassPlayerPage from "./ClassPlayerPage.vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import CoursesTab from "./CoursesTab.vue";

const plugin: FrontendPlugin = {
  id: "input",
  setup(context) {
    context.registerTab({
      id: "input-courses",
      title: "课程列表",
      side: "left",
      order: 10,
      component: CoursesTab,
    });
    context.registerPage({
      id: "class-player",
      title: "课次",
      icon: Play,
      component: ClassPlayerPage,
    });
    context.registerCommand({
      id: "input.refresh",
      title: "刷新课程列表",
      icon: RefreshCw,
      description: "重新加载课程列表和已展开课程的课次．",
      run: () => {
        window.dispatchEvent(new Event("input:refresh"));
      },
    });
  },
};

export default plugin;
