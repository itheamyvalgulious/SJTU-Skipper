<script setup lang="ts">
import { computed, provide } from "vue";
import { viewActiveKey } from "../core/viewUpdates";

const props = defineProps<{ active: boolean }>();
provide(
  viewActiveKey,
  computed(() => props.active),
);
</script>

<template
  ><slot /></template
>
