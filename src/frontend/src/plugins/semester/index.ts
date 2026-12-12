import type { FrontendPlugin } from "../../core/pluginRegistry";
import SemesterReviewTab from "./SemesterReviewTab.vue";

const plugin: FrontendPlugin = {
  id: "semester",
  setup(context) {
    context.registerTab({
      id: "semester",
      title: "学期复习",
      side: "right",
      order: 25,
      component: SemesterReviewTab,
    });
  },
};

export default plugin;
