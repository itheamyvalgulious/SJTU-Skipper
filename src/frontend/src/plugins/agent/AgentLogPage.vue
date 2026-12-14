<script setup lang="ts">
import AgentLog from "../../components/AgentLog.vue";
import { appStore } from "../../stores/app";
import { agentLogPage } from "./navigation";

const props = defineProps<{ pageId: string; sessionId: string; agentId: string }>();
function select(sessionId: string, agentId: string) {
  if (!appStore.can("agent.log.read")) return;
  const state = appStore.state;
  const session = state.agentLogSessions.find((item) => item.session_id === sessionId);
  if (!session) return;
  const target = agentLogPage(session, agentId);
  if (!state.openPages.some((page) => page.id === target.id)) {
    const current = state.openPages.find((page) => page.id === props.pageId);
    if (!current) return;
    Object.assign(current, target);
  }
  state.activePageId = target.id;
}
</script>

<template>
  <AgentLog
    v-if="appStore.can('agent.log.read')"
    :session-id="sessionId"
    :agent-id="agentId"
    allow-session-switch
    @select="select"
  />
</template>
