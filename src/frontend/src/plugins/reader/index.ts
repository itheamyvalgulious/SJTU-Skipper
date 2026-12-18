import { BookOpen } from "@lucide/vue";
import { defineAsyncComponent } from "vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import { appStore } from "../../stores/app";

const ReaderPage = defineAsyncComponent(() => import("./ReaderPage.vue"));
const ReaderToc = defineAsyncComponent(() => import("./ReaderToc.vue"));

const plugin: FrontendPlugin = {
  id: "reader",
  setup(context) {
    context.registerPage({
      permissions: ["reader.document.read"],
      id: "reader",
      title: "笔记",
      icon: BookOpen,
      component: ReaderPage,
      menu: "view",
    });
    context.registerCommand({
      permissions: ["reader.document.read"],
      id: "reader.open",
      title: "打开笔记",
      icon: BookOpen,
      description: "查看所选课次的笔记．",
      run: () => {
        const classId = appStore.state.selectedClassId;
        appStore.openPage({
          id: classId ? `reader:${classId}` : "reader",
          title: "笔记",
          kind: "reader",
          props: classId ? { classId } : {},
        });
      },
    });
    context.registerTab({
      permissions: ["reader.document.read"],
      id: "reader",
      title: "目录",
      side: "left",
      order: 30,
      component: ReaderToc,
    });
  },
};

export default plugin;
