import type { AgentLogSession } from "../../api/schemas";
import { scopeDisplayName, type OpenPage } from "../../stores/app";

// Keep a mounted detail view when its member (and thus its navigation ID) changes.
const viewKeys = new WeakMap<OpenPage, symbol>();
export function logViewKey(page: OpenPage): symbol {
  let key = viewKeys.get(page);
  if (!key) {
    key = Symbol(page.id);
    viewKeys.set(page, key);
  }
  return key;
}

export function agentLogPage(session: AgentLogSession, agentId: string): OpenPage {
  const sessionId = session.session_id;
  const prefix = `${sessionId}-`;
  const address =
    agentId === sessionId
      ? "main"
      : agentId.startsWith(prefix)
        ? agentId.slice(prefix.length)
        : agentId;
  const scopeLabel = scopeDisplayName(session.scope_kind ?? "class", session.class_id);
  return {
    id: `agent:${sessionId}:${agentId}`,
    title: `${scopeLabel} / ${session.phase} / ${session.step_id} / ${address}`,
    kind: "agent-log",
    props: { sessionId, agentId },
  };
}
