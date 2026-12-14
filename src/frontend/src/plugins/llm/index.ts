import type { FrontendPlugin } from "../../core/pluginRegistry";
import LlmSettingsSection from "./LlmSettingsSection.vue";

const plugin: FrontendPlugin = {
  id: "llm",
  setup(context) {
    context.registerSettingsSection({
      permissions: ["settings.personal.read", "llm.catalog.read"],
      id: "llm",
      title: "LLM",
      component: LlmSettingsSection,
    });
  },
};
export default plugin;
