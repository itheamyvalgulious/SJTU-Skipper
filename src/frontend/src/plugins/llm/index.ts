import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";

const LlmSettingsSection = defineAsyncComponent(() => import("./LlmSettingsSection.vue"));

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
