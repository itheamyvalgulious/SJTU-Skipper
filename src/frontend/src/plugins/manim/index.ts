import { Film } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";
import ManimPage from "./ManimPage.vue";

const plugin: FrontendPlugin = {
  id: "manim-video",
  setup(context) {
    context.registerPage({
      permissions: ["manim_video.lecture.read"],
      id: "manim-video",
      title: "Manim 视频",
      icon: Film,
      component: ManimPage,
      menu: "debug",
    });
    context.registerCommand({
      permissions: ["manim_video.lecture.read"],
      id: "manim.debug",
      title: "打开 Manim 视频",
      description: "从已发布讲义生成精简视频。",
      icon: Film,
      run: () =>
        appStore.openPage({
          id: "manim-video",
          title: "Manim 视频",
          kind: "manim-video",
          props: {},
        }),
    });
  },
};
export default plugin;
