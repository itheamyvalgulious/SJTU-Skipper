import type { FrontendPlugin } from "../../core/pluginRegistry";
import NotesTab from "./NotesTab.vue";
import SupplementRulesSection from "./SupplementRulesSection.vue";

const plugin: FrontendPlugin = {
  id: "notes",
  setup(context) {
    context.registerTab({
      id: "notes",
      title: "笔记",
      side: "right",
      order: 20,
      component: NotesTab,
    });
    context.registerSettingsSection({
      id: "notes-supplement-rules",
      title: "补充规则",
      component: SupplementRulesSection,
    });
  },
};

export default plugin;
