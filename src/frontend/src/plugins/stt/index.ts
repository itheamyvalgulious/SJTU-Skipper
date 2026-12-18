import { AudioLines } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const SttDebugPage = defineAsyncComponent(() => import("./SttDebugPage.vue"));

const plugin: FrontendPlugin = {
  id: "stt",
  setup(context) {
    context.registerPage({
      permissions: ["stt.transcript.read"],
      id: "stt-debug",
      title: "STT 调试",
      icon: AudioLines,
      component: SttDebugPage,
      menu: "debug",
    });
    context.registerCommand({
      permissions: ["stt.transcript.read"],
      id: "stt.debug",
      title: "打开 STT 调试",
      icon: AudioLines,
      description: "检查语音转写的输入和识别结果．",
      run: () =>
        appStore.openPage({ id: "stt-debug", title: "STT 调试", kind: "stt-debug", props: {} }),
    });
  },
};
export default plugin;
