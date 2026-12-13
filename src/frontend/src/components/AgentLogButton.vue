<script setup lang="ts">
import { Logs } from "@lucide/vue";
import AppButton from "./AppButton.vue";
import { appStore } from "../stores/app";

import type { AgentLogSession } from "../api/schemas";
import { agentLogPage } from "../plugins/agent/navigation";

const props = defineProps<{ session: AgentLogSession }>();
function open(): void {
  appStore.openPage(agentLogPage(props.session, props.session.session_id));
}
</script>

<template>
  <AppButton
    :icon="Logs"
    variant="text"
    type="button"
    :data-log-session-id="session.session_id"
    @click="open"
    ><slot /></AppButton
  >
</template>
