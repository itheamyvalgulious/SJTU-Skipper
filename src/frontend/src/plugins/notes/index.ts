import { FileText } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import NotesTab from "./NotesTab.vue";
import NoteStepPage from "./NoteStepPage.vue";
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
    context.registerPage({
      id: "note-step",
      title: "步骤产出",
      icon: FileText,
      component: NoteStepPage,
    });
    context.registerSettingsSection({
      id: "notes-supplement-rules",
      title: "补充规则",
      component: SupplementRulesSection,
    });
  },
};

export default plugin;
