import {
  computed,
  type InjectionKey,
  inject,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  type Ref,
  readonly,
  ref,
  watch,
} from "vue";
import type { WsEvent } from "../api/schemas";
import { WsClient } from "../api/ws";

export const viewActiveKey: InjectionKey<Readonly<Ref<boolean>>> = Symbol("view-active");

export function useViewUpdates(refresh: () => Promise<void>, matches: (event: WsEvent) => boolean) {
  const visible = inject(viewActiveKey, readonly(ref(true)));
  const mounted = ref(true);
  const active = computed(() => visible.value && mounted.value);
  onActivated(() => {
    mounted.value = true;
  });
  onDeactivated(() => {
    mounted.value = false;
  });
  let timer: number | undefined;
  let running = false;
  let pending = false;
  let disposed = false;
  async function flush(): Promise<void> {
    timer = undefined;
    if (!active.value || disposed) return;
    if (running) {
      pending = true;
      return;
    }
    running = true;
    try {
      await refresh();
    } finally {
      running = false;
      if (pending) {
        pending = false;
        schedule();
      }
    }
  }
  function schedule(): void {
    if (!active.value || disposed || timer !== undefined) return;
    timer = window.setTimeout(() => void flush(), 100);
  }
  const socket = new WsClient((connected) => {
    if (connected) schedule();
  });
  socket.subscribe((event) => {
    if (matches(event)) schedule();
  });
  watch(
    active,
    (visible) => {
      if (visible) socket.connect();
      else {
        socket.close();
        window.clearTimeout(timer);
        timer = undefined;
        pending = false;
      }
    },
    { immediate: true },
  );
  onBeforeUnmount(() => {
    disposed = true;
    socket.close();
    window.clearTimeout(timer);
  });
  return { active, schedule };
}
