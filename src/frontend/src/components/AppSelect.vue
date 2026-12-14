<script setup lang="ts" generic="T extends string | number | boolean | null">
import { Check } from "@lucide/vue";
import { type Component, computed } from "vue";
import AppDropdown from "./AppDropdown.vue";

defineOptions({ inheritAttrs: false });
const props = defineProps<{
  modelValue: T;
  options: readonly { value: T; label: string; icon?: Component; disabled?: boolean }[];
  disabled?: boolean;
  readonly?: boolean;
  required?: boolean;
  compact?: boolean;
  id?: string;
  placeholder?: string;
}>();
const emit = defineEmits<{ "update:modelValue": [value: T]; change: [value: T] }>();
const selected = computed(() =>
  props.options.find((option) => Object.is(option.value, props.modelValue)),
);
function select(value: T): void {
  if (props.disabled || props.readonly || Object.is(value, props.modelValue)) return;
  emit("update:modelValue", value);
  emit("change", value);
}
</script>

<template>
  <AppDropdown
    v-bind="$attrs"
    :id="id"
    :disabled="disabled"
    :readonly="readonly"
    :compact="compact"
    :aria-required="required || undefined"
    :title="selected?.label ?? placeholder ?? ''"
    :icon="selected?.icon"
    popup-role="listbox"
    match-width
  >
    <button
      v-for="(option, index) in options"
      :key="index"
      type="button"
      role="option"
      :data-option-value="option.value"
      :aria-selected="Object.is(option.value, modelValue)"
      :disabled="option.disabled"
      @click="select(option.value)"
    >
      <component :is="option.icon" v-if="option.icon" :size="16" aria-hidden="true" />
      <span class="option-label">{{ option.label }}</span>
      <Check v-if="Object.is(option.value, modelValue)" :size="16" aria-hidden="true" />
    </button>
  </AppDropdown>
</template>

<style scoped>
.option-label {
  flex: 1;
}
</style>
