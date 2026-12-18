import { ListTodo } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const QueuePage = defineAsyncComponent(() => import("./QueuePage.vue"));

const plugin: FrontendPlugin = {
  id: "scheduler",
  setup(context) {
    context.registerCommand({
      permissions: ["scheduler.state.read"],
      id: "scheduler.queue",
      title: "打开任务队列",
      icon: ListTodo,
      description: "查看课次处理任务的状态和执行进度．",
      run: () =>
        appStore.openPage({ id: "scheduler", title: "任务队列", kind: "scheduler", props: {} }),
    });
    context.registerPage({
      permissions: ["scheduler.state.read"],
      id: "scheduler",
      title: "任务队列",
      icon: ListTodo,
      component: QueuePage,
      menu: "view",
    });
  },
};

export default plugin;
