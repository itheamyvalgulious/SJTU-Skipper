import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";

const SemesterReviewTab = defineAsyncComponent(() => import("./SemesterReviewTab.vue"));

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
