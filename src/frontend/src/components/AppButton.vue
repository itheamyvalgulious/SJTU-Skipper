<script setup lang="ts">
import type { Component } from "vue";

withDefaults(
  defineProps<{
    variant?: "primary" | "secondary" | "danger" | "text";
    type?: "button" | "submit" | "reset";
    disabled?: boolean;
    icon?: Component;
    iconOnly?: boolean;
    busy?: boolean;
  }>(),
  { variant: "secondary", type: "button", disabled: false, iconOnly: false, busy: false },
);
</script>

<template>
  <button
    :type="type"
    :disabled="disabled || busy"
    :aria-busy="busy || undefined"
    class="app-button"
    :class="[variant, { 'icon-only': iconOnly, busy }]"
  >
    <component
      :is="icon"
      v-if="icon"
      class="button-icon"
      :size="16"
      :stroke-width="1.75"
      aria-hidden="true"
    />
    <slot v-if="!iconOnly" />
  </button>
</template>

<style scoped>
.app-button {
  display: inline-flex;
  justify-content: center;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 7px 16px;
  border: 1px solid var(--accent);
  border-radius: 999px;
  background: var(--surface);
  color: var(--accent);
  font-weight: 500;
  line-height: 1.4;
  text-decoration: none;
}
.app-button:hover:not(:disabled) {
  background: var(--hover);
}
.app-button.primary {
  border-color: transparent;
  background: var(--accent);
  color: var(--on-accent);
}
.app-button.primary:hover:not(:disabled) {
  background: color-mix(in srgb, var(--accent) 88%, var(--fg));
}
.app-button.danger {
  color: var(--error);
  border-color: color-mix(in srgb, var(--error) 40%, var(--border));
}
.app-button.danger:hover:not(:disabled) {
  background: color-mix(in srgb, var(--error) 10%, var(--surface));
}
.app-button.text {
  border-color: transparent;
  background: transparent;
  padding-inline: 10px;
}
.app-button.icon-only {
  width: 32px;
  height: 32px;
  min-height: 32px;
  padding: 7px;
  flex-shrink: 0;
}
.button-icon {
  flex-shrink: 0;
}
.busy .button-icon {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .busy .button-icon {
    animation: none;
  }
}
.app-button:disabled {
  opacity: 0.55;
  cursor: default;
}
</style>
