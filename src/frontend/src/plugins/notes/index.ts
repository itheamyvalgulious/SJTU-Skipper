import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";

const NotesTab = defineAsyncComponent(() => import("./NotesTab.vue"));

const plugin: FrontendPlugin = {
  id: "notes",
  setup(context) {
    context.registerTab({
      permissions: ["account.login"],
      id: "notes",
      title: "笔记",
      side: "right",
      order: 20,
      component: NotesTab,
    });
  },
};

export default plugin;
