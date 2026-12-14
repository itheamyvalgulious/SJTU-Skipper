import {
  computed,
  type InjectionKey,
  inject,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  type Ref,
  type WatchSource,
  readonly,
  ref,
  watch,
} from "vue";
import type { WsEvent } from "../api/schemas";
import { WsClient } from "../api/ws";

export const viewActiveKey: InjectionKey<Readonly<Ref<boolean>>> = Symbol("view-active");

// A scope can change from A to B and back to A before the first response arrives.
export function useLatestRequest(...sources: WatchSource[]) {
  let sequence = 0;
  let disposed = false;
  if (sources.length)
    watch(
      sources,
      () => {
        ++sequence;
      },
      { flush: "sync" },
    );
  onBeforeUnmount(() => {
    disposed = true;
  });
  return () => {
    const request = ++sequence;
    return () => !disposed && request === sequence;
  };
}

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
  let generation = 0;
  let disposed = false;
  async function flush(): Promise<void> {
    timer = undefined;
    if (!active.value || disposed) return;
    if (running) {
      pending = true;
      return;
    }
    const current = generation;
    running = true;
    try {
      await refresh();
    } catch (cause) {
      if (
        !disposed &&
        active.value &&
        !(cause instanceof DOMException && cause.name === "AbortError")
      ) {
        console.error(cause);
      }
    } finally {
      if (current === generation) {
        running = false;
        if (pending) {
          pending = false;
          schedule();
        }
      }
    }
  }
  function schedule(): void {
    if (!active.value || disposed || timer !== undefined) return;
    timer = window.setTimeout(() => void flush(), 100);
  }
  function invalidate(): void {
    ++generation;
    pending = false;
    running = false;
    window.clearTimeout(timer);
    timer = undefined;
    schedule();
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
      if (visible) {
        socket.connect();
        schedule();
      } else {
        socket.close();
        invalidate();
      }
    },
    { immediate: true },
  );
  onBeforeUnmount(() => {
    disposed = true;
    socket.close();
    window.clearTimeout(timer);
  });
  return { active, schedule, invalidate };
}
