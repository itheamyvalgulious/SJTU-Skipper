import { ScrollText } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import AgentLogPage from "./AgentLogPage.vue";

const plugin: FrontendPlugin = {
  id: "agent",
  setup(context) {
    context.registerPage({
      permissions: ["agent.log.read"],
      id: "agent-log",
      title: "Agent 日志",
      icon: ScrollText,
      component: AgentLogPage,
    });
  },
};

export default plugin;
