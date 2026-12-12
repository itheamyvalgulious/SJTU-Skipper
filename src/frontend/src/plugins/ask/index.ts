import type { FrontendPlugin } from "../../core/pluginRegistry";

const plugin: FrontendPlugin = {
  id: "ask",
  setup(context) {
    for (const [intensity, title] of [
      ["instant", "提问（快速）"],
      ["research", "提问（深度）"],
    ] as const) {
      context.registerSelectionAction({
        id: `ask.ask.${intensity}`,
        title,
        run: ({ text, before, after, classId, targetPath, parentQaId }) => {
          window.dispatchEvent(
            new CustomEvent("reader:ask", {
              detail: { text, before, after, classId, targetPath, parentQaId, intensity },
            }),
          );
        },
      });
    }
  },
};

export default plugin;
