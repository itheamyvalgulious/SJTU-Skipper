import type { FrontendPlugin } from "../../core/pluginRegistry";
import SemesterReviewTab from "./SemesterReviewTab.vue";

const plugin: FrontendPlugin = {
  id: "semester",
  setup(context) {
    context.registerTab({
      permissions: ["semester.review.read"],
      id: "semester",
      title: "学期复习",
      side: "left",
      order: 20,
      component: SemesterReviewTab,
    });
  },
};

export default plugin;
