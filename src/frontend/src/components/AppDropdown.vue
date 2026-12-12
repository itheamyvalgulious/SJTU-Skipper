<script setup lang="ts">
import {
  nextTick,
  onBeforeUnmount,
  onUpdated,
  ref,
  useId,
  watch,
  type Component,
  type CSSProperties,
} from "vue";
import { ChevronDown } from "@lucide/vue";

defineOptions({ inheritAttrs: false });
const props = withDefaults(
  defineProps<{
    title?: string;
    icon?: Component | undefined;
    disabled?: boolean;
    readonly?: boolean;
    compact?: boolean;
    showChevron?: boolean;
    popupRole?: "menu" | "listbox";
    matchWidth?: boolean;
    placement?: "auto" | "bottom-start" | "bottom-end" | "top-start" | "top-end";
    id?: string | undefined;
  }>(),
  { popupRole: "menu", placement: "auto", showChevron: true },
);
const emit = defineEmits<{ open: []; close: [] }>();
const generatedId = useId();
const trigger = ref<HTMLButtonElement>();
const popup = ref<HTMLElement>();
const isOpen = ref(false);
const popupStyle = ref<CSSProperties>({ visibility: "hidden" });
const popupId = `${generatedId}-popup`;
let resizeObserver: ResizeObserver | undefined;

function items(): HTMLElement[] {
  if (!popup.value) return [];
  return Array.from(
    popup.value.querySelectorAll<HTMLElement>(
      'button, a[href], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="option"]',
    ),
  ).filter(
    (item) =>
      !item.matches(':disabled, [aria-disabled="true"], [hidden]') &&
      item.getClientRects().length > 0,
  );
}
function prepareItems(available = items(), current: Element | null = document.activeElement): void {
  for (const item of available) {
    if (props.popupRole === "menu" && !item.hasAttribute("role"))
      item.setAttribute("role", "menuitem");
    item.tabIndex = item === current ? 0 : -1;
  }
}
function focusItem(available: HTMLElement[], item: HTMLElement | undefined): void {
  prepareItems(available, item ?? null);
  (item ?? popup.value)?.focus({ preventScroll: true });
  item?.scrollIntoView({ block: "nearest" });
}
function positionPopup(): void {
  if (!trigger.value || !popup.value) return;
  const rect = trigger.value.getBoundingClientRect();
  const edge = 8;
  const gap = 6;
  const width = Math.max(0, window.innerWidth - edge * 2);
  const below = Math.max(0, window.innerHeight - rect.bottom - gap - edge);
  const above = Math.max(0, rect.top - gap - edge);
  const naturalHeight = popup.value.scrollHeight + 2;
  const top =
    props.placement.startsWith("top") ||
    (props.placement === "auto" && naturalHeight > below && above > below);
  const maxHeight = top ? above : below;
  const popupWidth = Math.min(
    width,
    Math.max(popup.value.getBoundingClientRect().width, props.matchWidth ? rect.width : 180),
  );
  const alignEnd = props.placement.endsWith("end");
  popupStyle.value = {
    visibility: "visible",
    minWidth: `${Math.min(width, props.matchWidth ? rect.width : 180)}px`,
    maxWidth: `${width}px`,
    maxHeight: `${maxHeight}px`,
    left: `${Math.max(edge, Math.min(alignEnd ? rect.right - popupWidth : rect.left, window.innerWidth - popupWidth - edge))}px`,
    top: `${top ? Math.max(edge, rect.top - gap - Math.min(naturalHeight, maxHeight)) : rect.bottom + gap}px`,
  };
}
function stopListening(): void {
  document.removeEventListener("pointerdown", onOutsidePointer, true);
  document.removeEventListener("focusin", onDocumentFocus);
  document.removeEventListener("keydown", onDocumentKeydown);
  window.removeEventListener("resize", positionPopup);
  window.removeEventListener("scroll", positionPopup, true);
  resizeObserver?.disconnect();
  resizeObserver = undefined;
}
function close(returnFocus = true): void {
  if (!isOpen.value) return;
  const active = document.activeElement;
  const shouldReturn = returnFocus && (active === document.body || !!popup.value?.contains(active));
  isOpen.value = false;
  stopListening();
  if (shouldReturn) trigger.value?.focus({ preventScroll: true });
  emit("close");
}
async function open(edge?: "first" | "last"): Promise<void> {
  if (props.disabled || props.readonly || isOpen.value) return;
  popupStyle.value = { visibility: "hidden" };
  isOpen.value = true;
  await nextTick();
  if (!isOpen.value || !popup.value || !trigger.value) return;
  positionPopup();
  const available = items();
  const selected = available.find((item) => item.getAttribute("aria-selected") === "true");
  focusItem(
    available,
    edge === "last"
      ? available.at(-1)
      : edge === "first"
        ? available[0]
        : (selected ?? available[0]),
  );
  document.addEventListener("pointerdown", onOutsidePointer, true);
  document.addEventListener("focusin", onDocumentFocus);
  document.addEventListener("keydown", onDocumentKeydown);
  window.addEventListener("resize", positionPopup);
  window.addEventListener("scroll", positionPopup, true);
  resizeObserver = new ResizeObserver(positionPopup);
  resizeObserver.observe(trigger.value);
  resizeObserver.observe(popup.value);
  emit("open");
}
function isInside(target: EventTarget | null): boolean {
  return (
    target instanceof Node && (!!trigger.value?.contains(target) || !!popup.value?.contains(target))
  );
}
function onOutsidePointer(event: PointerEvent): void {
  if (!isInside(event.target)) close(false);
}
function onDocumentFocus(event: FocusEvent): void {
  if (!isInside(event.target)) close(false);
}
function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    close();
  }
}
function onTriggerKeydown(event: KeyboardEvent): void {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  if (isOpen.value) {
    const available = items();
    focusItem(
      available,
      event.key === "ArrowUp" || event.key === "End" ? available.at(-1) : available[0],
    );
  } else {
    void open(
      event.key === "End" || (event.key === "ArrowUp" && props.popupRole === "menu")
        ? "last"
        : event.key === "Home"
          ? "first"
          : undefined,
    );
  }
}
function onPopupKeydown(event: KeyboardEvent): void {
  if (event.key === "Tab") {
    close();
    return;
  }
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const available = items();
  const index = available.indexOf(document.activeElement as HTMLElement);
  if (event.key === "Home") focusItem(available, available[0]);
  else if (event.key === "End") focusItem(available, available.at(-1));
  else if (available.length)
    focusItem(
      available,
      available[
        (index + (event.key === "ArrowDown" ? 1 : -1) + available.length) % available.length
      ],
    );
}
function onPopupClick(event: MouseEvent): void {
  const item =
    event.target instanceof Element
      ? event.target.closest<HTMLElement>('button, a[href], [role^="menuitem"], [role="option"]')
      : null;
  if (item && popup.value?.contains(item) && !item.matches(':disabled, [aria-disabled="true"]'))
    close();
}
watch(
  () => props.disabled || props.readonly,
  (unavailable) => {
    if (unavailable) close();
  },
);
onUpdated(() => {
  if (isOpen.value) prepareItems();
});
onBeforeUnmount(stopListening);
defineExpose({ close, open });
</script>

<template>
  <button
    v-bind="$attrs"
    :id="id ?? `${generatedId}-trigger`"
    ref="trigger"
    type="button"
    class="app-dropdown-trigger"
    :class="{ compact }"
    :disabled="disabled"
    :role="popupRole === 'listbox' ? 'combobox' : undefined"
    :aria-haspopup="popupRole"
    :aria-expanded="isOpen"
    :aria-controls="isOpen ? popupId : undefined"
    :aria-readonly="popupRole === 'listbox' && readonly ? true : undefined"
    @click="isOpen ? close(false) : open()"
    @keydown="onTriggerKeydown"
  >
    <slot name="trigger" :open="isOpen">
      <component :is="icon" v-if="icon" :size="16" aria-hidden="true" />
      <span class="app-dropdown-title">{{ title }}</span>
    </slot>
    <ChevronDown v-if="showChevron" class="app-dropdown-chevron" :size="14" aria-hidden="true" />
  </button>
  <Teleport to="body">
    <!-- biome-ignore lint/a11y/noStaticElementInteractions: The popup role is menu or listbox. -->
    <div
      v-if="isOpen"
      :id="popupId"
      ref="popup"
      class="app-dropdown-popup"
      :role="popupRole"
      :aria-labelledby="id ?? `${generatedId}-trigger`"
      :style="popupStyle"
      tabindex="-1"
      @keydown="onPopupKeydown"
      @click="onPopupClick"
      @focusin="prepareItems()"
    >
      <slot :close="close" />
    </div>
  </Teleport>
</template>

<style scoped>
.app-dropdown-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
  min-height: 36px;
  padding: 7px 12px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  color: var(--fg);
  font-size: 13px;
  font-weight: 500;
  text-align: left;
}
.app-dropdown-trigger:hover:not(:disabled),
.app-dropdown-trigger[aria-expanded="true"] {
  background: var(--hover);
  color: var(--fg);
}
.app-dropdown-trigger.compact {
  min-height: 34px;
  border-color: transparent;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
}
.app-dropdown-trigger.compact:hover:not(:disabled),
.app-dropdown-trigger.compact[aria-expanded="true"] {
  background: var(--hover);
  color: var(--fg);
}
.app-dropdown-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.app-dropdown-trigger :deep(svg) {
  flex-shrink: 0;
}
.app-dropdown-chevron {
  margin-left: auto;
  color: var(--muted);
}
.app-dropdown-popup {
  position: fixed;
  z-index: 1000;
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow: auto;
  overscroll-behavior: contain;
  padding: 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-raised);
  color: var(--fg);
  box-shadow: var(--shadow-lg);
}
.app-dropdown-popup :deep(button),
.app-dropdown-popup :deep(a[role="menuitem"]) {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  width: 100%;
  min-height: 34px;
  padding: 7px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--fg);
  font-size: 13px;
  font-weight: 400;
  text-align: left;
  text-decoration: none;
  white-space: nowrap;
}
.app-dropdown-popup :deep(button:hover:not(:disabled)),
.app-dropdown-popup :deep(a[role="menuitem"]:hover),
.app-dropdown-popup :deep([role="menuitem"]:focus),
.app-dropdown-popup :deep([role="option"]:focus) {
  background: var(--hover);
  color: var(--fg);
}
.app-dropdown-popup :deep([aria-selected="true"]) {
  color: var(--accent);
  background: var(--accent-soft);
}
.app-dropdown-popup :deep(svg) {
  flex-shrink: 0;
}
</style>
