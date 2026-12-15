export interface CompactionOverrides {
  "compaction.enabled"?: boolean;
  "compaction.experimentalContextManagement"?: boolean;
  "compaction.midTurnEnabled"?: boolean;
  "compaction.methodOrder"?: string[];
  "compaction.thresholdPercent"?: number;
  "compaction.thresholdTokens"?: number;
  "compaction.modelThresholds"?: Record<string, number | string | null>;
  "compaction.modelThresholdsEnabled"?: boolean;
  "compaction.handoffSaveToDisk"?: boolean;
  "compaction.handoffTimeoutSeconds"?: number;
  "compaction.remoteStreamingV2Enabled"?: boolean;
  "compaction.asyncEnabled"?: boolean;
  "compaction.reserveTokens"?: number;
  "compaction.summaryMaxTokens"?: number;
  "compaction.keepRecentTokens"?: number;
  "compaction.autoContinue"?: boolean;
  "compaction.remoteEndpoint"?: string;
  "compaction.v2RetainedMessageBudget"?: number;
  "compaction.idleEnabled"?: boolean;
  "compaction.idleMethodOrder"?: string[];
  "compaction.idleThresholdTokens"?: number;
  "compaction.idleTimeoutSeconds"?: number;
}

import type { AuthStorageData } from "@oh-my-pi/pi-ai";
import { Effort, type } from "@oh-my-pi/pi-ai";
import type { ModelsConfig } from "@oh-my-pi/pi-coding-agent/config/models-config-schema";
import type { ExecutionBlock, ExecutionMetrics } from "./execution";
import type { ToolCallRecord } from "./extensions";
import type { ReviewOptions } from "./review";

export enum AgentRole {
  DEFAULT = "default",
  COMPACTION = "compaction",
}

export enum IpcMethod {
  PING = "ping",
  INFO = "info",
  CONFIGURE = "configure",
  TELEMETRY_CONFIGURE = "telemetry_configure",
  CATALOG = "catalog",
  DISCOVER = "discover",
  MODELS_SET = "models_set",
  PROVIDER_SET = "provider_set",
  PROVIDER_REMOVE = "provider_remove",
  ROLE_SET = "role_set",
  ROLES_SYNC = "roles_sync",
  GENERATE = "generate",
  CREATE_SESSION = "create_session",
  RUN = "run",
  MESSAGE = "message",
  CANCEL = "cancel",
  CLOSE_SESSION = "close_session",
  COMPACT = "compact",
  LOGOUT = "logout",
  CREDENTIALS = "credentials",
  IMPORT_CREDENTIALS = "import_credentials",
}

export enum IpcResponseType {
  ERROR = "error",
  EVENT = "event",
  RESULT = "result",
  PERSISTENCE = "persistence",
}

export enum RuntimeEvent {
  EXECUTION = "agent.execution",
  SUBAGENT = "agent.subagent",
  FILE = "agent.file",
  DELTA = "agent.delta",
  REASONING = "agent.reasoning",
  TOOL_CALL = "agent.tool_call",
  TOOL_RESULT = "agent.tool_result",
  RUN_READY = "agent.run.ready",
  MESSAGE = "agent.message",
  LLM_ATTEMPT = "llm.attempt",
  LLM_DELTA = "llm.delta",
  LLM_REASONING = "llm.reasoning",
}

export enum WorkspaceTool {
  READ = "read",
  GREP = "grep",
  GLOB = "glob",
  EDIT = "edit",
  WRITE = "write",
  REQUEST_REVIEW = "request_review",
  SPAWN_SUBAGENT = "spawn_subagent",
  WAIT_SUBAGENT = "wait_subagent",
  LIST_AGENTS = "list_agents",
  SEND_MESSAGE = "send_message",
}

export enum ReasoningMode {
  OFF = "off",
  AUTO = "auto",
}

export enum ImageDetail {
  AUTO = "auto",
  LOW = "low",
  HIGH = "high",
}

export enum ProviderSource {
  CONFIG = "config",
  PROJECT = "project",
}

export interface RuntimeEventData {
  session_id?: string;
  step?: number;
  block?: ExecutionBlock;
  metrics?: ExecutionMetrics;
  text?: string;
  delta?: string;
  name?: string;
  arguments?: ToolCallRecord["arguments"];
  result?: ToolCallRecord["result"];
  tool_call_id?: string;
  role?: string;
  content?: string;
  file?: string;
  path?: string;
  previous?: string;
  deleted?: boolean;
  child_id?: string;
  round?: number;
  stale?: boolean;
  event?: RuntimeEvent;
  finished?: boolean;
  block_ids?: string[];
  attempt?: number;
  outcome?: "thinking_loop" | "error" | "success";
  error?: string;
}
export type Emit = (name: RuntimeEvent, data: RuntimeEventData) => void;

export const agentRoleSchema = type("string").atLeastLength(1);
export const workspaceToolSchema = type.enumerated(...Object.values(WorkspaceTool));

const nonemptyString = type("string").atLeastLength(1);
const finiteNumber = type("number").narrow(Number.isFinite);

const stringMap = type({ "[string]": "string" });
const imageDataUrl = nonemptyString
  .matching(
    /^data:image\/[A-Za-z0-9.+-]+;base64,(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/,
  )
  .narrow((value) => value.slice(value.indexOf(",") + 1).length > 0);

export const textPartSchema = type({
  "+": "reject",
  type: "'text'",
  text: "string",
});
export const imagePartSchema = type({
  "+": "reject",
  type: "'image_url'",
  image_url: {
    "+": "reject",
    url: imageDataUrl,
    "detail?": type.enumerated(...Object.values(ImageDetail)),
  },
});
const messageMetadata = {
  "name?": "string | null",
  "tool_calls?": type("never").array(),
  "tool_call_id?": "null",
} as const;
const systemMessageSchema = type({
  "+": "reject",
  ...messageMetadata,
  role: "'system'",
  content: type("string").or(textPartSchema.array()),
});
const conversationMessageSchema = type({
  "+": "reject",
  ...messageMetadata,
  role: "'user' | 'assistant' | 'developer'",
  content: type("string").or(textPartSchema.or(imagePartSchema).array()),
});

export const generateInputSchema = type({
  "board_recognition?": "boolean",
  "+": "reject",
  messages: systemMessageSchema.or(conversationMessageSchema).array().atLeastLength(1),
  "role?": agentRoleSchema,
  "selector?": nonemptyString,
  "user_id?": nonemptyString,
  "class_id?": nonemptyString,
  "session_id?": "string | null",
  "system_prompt?": "string",
  "max_tokens?": type("number.integer > 0").or("null"),
  "timeout_ms?": "0 < number.integer <= 2147483647",
  "expected_model?": nonemptyString,
  "expected_reasoning?": "string | null",
  "temperature?": finiteNumber.atLeast(0).or("null"),
  "reasoning?": type
    .enumerated(
      Effort.Minimal,
      Effort.Low,
      Effort.Medium,
      Effort.High,
      Effort.XHigh,
      Effort.Max,
      Effort.Persistent,
    )
    .or(type.enumerated(...Object.values(ReasoningMode))),
});
export type GenerateInput = typeof generateInputSchema.infer;

const apiKeyCredentialSchema = type({
  "+": "reject",
  type: "'api_key'",
  key: nonemptyString,
  "source?": "'login'",
});
const oauthCredentialSchema = type({
  "+": "reject",
  type: "'oauth'",
  access: nonemptyString,
  refresh: nonemptyString,
  expires: finiteNumber.atLeast(0),
  "enterpriseUrl?": "string",
  "projectId?": "string",
  "email?": "string",
  "accountId?": "string",
  "apiEndpoint?": "string",
  "orgId?": "string",
  "org_id?": "string",
  "orgName?": "string",
  "region?": "string",
  "inferenceRegion?": "'global' | 'eu' | 'us'",
  "activeOrganizationId?": "string",
  "authorizedAt?": finiteNumber.atLeast(0),
});
const storedCredentialSchema = apiKeyCredentialSchema.or(oauthCredentialSchema);
function normalizeCredential(credential: typeof storedCredentialSchema.infer) {
  if (credential.type === "api_key") return credential;
  const { org_id, ...oauth } = credential;
  return {
    ...oauth,
    ...((oauth.orgId ?? org_id) === undefined ? {} : { orgId: oauth.orgId ?? org_id }),
  };
}
export const credentialSchema = storedCredentialSchema.pipe(normalizeCredential);
export const credentialsSchema = type({
  "[string]": storedCredentialSchema.or(storedCredentialSchema.array()),
}).pipe((providers) =>
  Object.fromEntries(
    Object.entries(providers).map(([provider, credential]) => [
      provider,
      Array.isArray(credential)
        ? credential.map(normalizeCredential)
        : normalizeCredential(credential),
    ]),
  ),
);
export type Credential = typeof credentialSchema.infer;

// The SDK validates native model fields. Preserve them for its configuration parser.
const modelSchema = type({ id: nonemptyString, "[string]": "unknown" });
const providerSchema = type({
  "api?": "string",
  "auth?": "'apiKey' | 'oauth' | 'none'",
  "apiKey?": "string",
  "baseUrl?": "string",
  models: modelSchema.array().atLeastLength(1),
  "[string]": "unknown",
});
export const modelsConfigurationSchema = type({
  providers: type({ "[string]": providerSchema }),
  "[string]": "unknown",
}).pipe((config) => config as ModelsConfiguration);
type NativeProvider = NonNullable<ModelsConfig["providers"]>[string];
export type ModelDefinition = NonNullable<NativeProvider["models"]>[number];
export type ProviderDefinition = Omit<NativeProvider, "models"> & { models: ModelDefinition[] };
export type ModelsConfiguration = Omit<ModelsConfig, "providers"> & {
  providers: Record<string, ProviderDefinition>;
};
export const rolesConfigurationSchema = type({ "[string]": "string" });
export const roleDefinitionSchema = type({
  id: agentRoleSchema,
  title: nonemptyString,
  input: type.enumerated("text", "image").array(),
  "default_selector?": nonemptyString,
});
export const roleDefinitionsSchema = roleDefinitionSchema.array();
export type RoleDefinition = typeof roleDefinitionSchema.infer;

export const telemetryConfigSchema = type({
  "+": "reject",
  enabled: "boolean",
  endpoint: "string",
  service_name: nonemptyString,
  headers: stringMap,
  traces: "boolean",
  metrics: "boolean",
  logs: "boolean",
  export_interval_ms: finiteNumber,
});
export type TelemetryConfig = typeof telemetryConfigSchema.infer;

export const runtimeBootstrapSchema = type({
  "models?": modelsConfigurationSchema,
  "roles?": rolesConfigurationSchema,
  "registered_roles?": roleDefinitionsSchema,
  "telemetry?": telemetryConfigSchema,
  credentials: credentialsSchema,
});
export interface RuntimeBootstrap {
  models?: ModelsConfiguration;
  roles?: Record<string, string>;
  registered_roles?: RoleDefinition[];
  telemetry?: TelemetryConfig;
  credentials: AuthStorageData;
}
export interface PersistenceSnapshot {
  settings?: { models: ModelsConfiguration; roles: Record<string, string> };
  credentials?: AuthStorageData;
}
export interface RuntimePersistence {
  models?: ModelsConfiguration;
  roles?: Record<string, string>;
  credentials?: AuthStorageData;
  save: (snapshot: PersistenceSnapshot) => void;
}

export const openCodeTokenResponseSchema = type({
  access_token: nonemptyString,
  "refresh_token?": nonemptyString,
  expires_in: finiteNumber.moreThan(0),
  "org_id?": "string",
  "token_type?": "string",
});
const extensionFields = {
  "context?": "true",
  "prompts?": "string[]",
  "tools?": type({
    name: nonemptyString,
    description: "string",
    parameters: { "[string]": "unknown" },
    "label?": "string",
  }).array(),
  "completion_hooks?": type({
    owner: nonemptyString,
    id: nonemptyString,
    priority: "number.integer",
  }).array(),
} as const;
export const extensionsSchema = type({
  ...extensionFields,
  "assistant?": type(extensionFields),
  "reviewer?": type(extensionFields),
});
export type SessionExtensions = typeof extensionsSchema.infer;

export interface CreateSessionInput {
  id: string;
  role?: string;
  selector?: string;
  role_selectors?: Record<string, string>;
  user_id?: string;
  class_id?: string;
  extensions?: SessionExtensions;
  prompt?: string;
  files?: Record<string, string>;
  readonly?: string[];
  tools?: string[];
  compaction?: CompactionOverrides;
  meta?: {
    assistant?: { role: string; limit: number; system: string; readonly?: boolean; maxSteps?: number };
    review?: ReviewOptions;
    review_targets?: string[];
    changed_targets?: string[];
    max_steps?: number;
  };
}
export interface IpcParams {
  [IpcMethod.PING]: object;
  [IpcMethod.INFO]: object;
  [IpcMethod.CATALOG]: object;
  [IpcMethod.CONFIGURE]: {
    models: string | ModelsConfiguration;
    roles: string | Record<string, string>;
    allow_unresolved_roles?: boolean;
  };
  [IpcMethod.TELEMETRY_CONFIGURE]: TelemetryConfig;
  [IpcMethod.ROLES_SYNC]: { roles: RoleDefinition[]; selectors?: Record<string, string> };
  [IpcMethod.DISCOVER]: { provider: string };
  [IpcMethod.MODELS_SET]: { provider: string; models: ModelDefinition[] };
  [IpcMethod.PROVIDER_SET]:
    | { id: string; definition: ProviderDefinition }
    | {
        id: string;
        base_url?: string;
        api?: ProviderDefinition["api"];
        auth?: ProviderDefinition["auth"];
      };
  [IpcMethod.PROVIDER_REMOVE]: { provider: string };
  [IpcMethod.ROLE_SET]: { role: string; selector: string };
  [IpcMethod.GENERATE]: GenerateInput;
  [IpcMethod.CREATE_SESSION]: CreateSessionInput;
  [IpcMethod.RUN]: {
    session_id: string;
    instruction: string;
    follow_ups?: string[];
    synthetic?: boolean;
  };
  [IpcMethod.MESSAGE]: { session_id: string; message: string };
  [IpcMethod.CANCEL]: { session_id: string };
  [IpcMethod.CLOSE_SESSION]: { session_id: string };
  [IpcMethod.COMPACT]: { session_id: string };
  [IpcMethod.LOGOUT]: { provider: string };
  [IpcMethod.CREDENTIALS]: { provider: string; key: string };
  [IpcMethod.IMPORT_CREDENTIALS]: { provider: string; credential: Credential };
}
export type IpcOperation = { [M in IpcMethod]: [method: M, params: IpcParams[M]] }[IpcMethod];
export type IpcRequest = {
  [M in IpcMethod]: {
    id: string;
    method: M;
    params: IpcParams[M];
    traceparent?: string;
    task?: { phase: string; stage?: string };
  };
}[IpcMethod];

export function validate<T>(
  schema: { assert(value: unknown): T },
  value: unknown,
  label: string,
): T {
  try {
    return schema.assert(value);
  } catch {
    // Schema diagnostics can include credentials or message contents.
    throw new Error(`Invalid ${label}`);
  }
}
