<script setup lang="ts">
import { computed } from "vue";
import { formatMediaError } from "../../core/mediaErrors";
import { appStore } from "../../stores/app";
import PrepareProgress from "./PrepareProgress.vue";

const props = defineProps<{ classId: string }>();
const prepare = computed(() =>
  appStore.state.schedulerState.phases.find(
    (phase) =>
      phase.scope.kind === "class" && phase.scope.id === props.classId && phase.phase === "prepare",
  ),
);
</script>

<template>
  <section v-if="appStore.can('scheduler.state.read') && prepare">
    <PrepareProgress :phase="prepare" />
    <p
      v-if="
        prepare.meta.error &&
        prepare.meta.error !== prepare.meta.initialization?.error &&
        !prepare.groups.some((group) => group.steps.some((step) => step.error))
      "
      role="alert"
    >
      {{ formatMediaError(prepare.meta.error) }}
    </p>
    <p
      v-for="step in prepare.groups.flatMap((group) => group.steps).filter((step) => step.error)"
      :key="step.id"
      role="alert"
    >
      {{ step.id }}：{{ formatMediaError(step.error) }}
    </p>
  </section>
</template>

<style scoped>
[role="alert"] {
  color: var(--error);
}
</style>
