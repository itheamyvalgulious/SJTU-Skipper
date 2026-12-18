import { Play, RefreshCw } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";

const ClassPlayerPage = defineAsyncComponent(() => import("./ClassPlayerPage.vue"));
const CoursesTab = defineAsyncComponent(() => import("./CoursesTab.vue"));

const plugin: FrontendPlugin = {
  id: "input",
  setup(context) {
    context.registerTab({
      permissions: ["input.course.read"],
      id: "input-courses",
      title: "课程列表",
      side: "left",
      order: 10,
      component: CoursesTab,
    });
    context.registerPage({
      permissions: ["input.course.read", "input.media.read"],
      id: "class-player",
      title: "课次",
      icon: Play,
      component: ClassPlayerPage,
    });
    context.registerCommand({
      permissions: ["input.course.read", "input.course.refresh"],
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
