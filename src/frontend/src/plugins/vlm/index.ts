import { ScanEye } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const VlmDebugPage = defineAsyncComponent(() => import("./VlmDebugPage.vue"));

const plugin: FrontendPlugin = {
  id: "vlm",
  setup(context) {
    context.registerPage({
      permissions: ["vlm.board.read"],
      id: "vlm-debug",
      title: "VLM 调试",
      icon: ScanEye,
      component: VlmDebugPage,
      menu: "debug",
    });
    context.registerCommand({
      permissions: ["vlm.board.read"],
      id: "vlm.debug",
      title: "打开 VLM 调试",
      icon: ScanEye,
      description: "检查板书识别的画面和识别结果．",
      run: () =>
        appStore.openPage({ id: "vlm-debug", title: "VLM 调试", kind: "vlm-debug", props: {} }),
    });
  },
};
export default plugin;
