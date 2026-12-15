import { mkdir, rename, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { compact as compactContext } from "@oh-my-pi/pi-agent-core/compaction";
import type { Api, Model } from "@oh-my-pi/pi-ai";
import { type AssistantMessage, AuthStorage, completeSimple } from "@oh-my-pi/pi-ai";
import { createAgentSession, SessionManager, Settings } from "@oh-my-pi/pi-coding-agent";
import { ModelRegistry } from "@oh-my-pi/pi-coding-agent/config/model-registry";
import {
  type ResolvedModelRoleValue,
  resolveExplicitModelRole,
  resolveModelRoleValue,
} from "@oh-my-pi/pi-coding-agent/config/model-resolver";
import { getModelsConfigSchema } from "@oh-my-pi/pi-coding-agent/config/models-config-schema-bundle";
import type { ExtensionFactory } from "@oh-my-pi/pi-coding-agent/extensibility/extensions/types";
import type { AgentSession } from "@oh-my-pi/pi-coding-agent/session/agent-session";
import { USER_INTERRUPT_LABEL } from "@oh-my-pi/pi-coding-agent/session/messages";
import { resolveEditMode } from "@oh-my-pi/pi-coding-agent/utils/edit-mode";
import { type DiscoveredModel, normalizeModels } from "./discovery";
import { observeExecution } from "./execution";
import {
  type CompletionHookResult,
  completionHooks,
  diagramStatus,
  type ExtensionToolResult,
  extensionTools,
  type RuntimeCallback,
  type ToolCallRecord,
  withoutToolImages,
} from "./extensions";
import { generate } from "./generate";
import { registerOpenCode } from "./opencode";
import { providerView } from "./provider-view";
import { ReviewGate, type SceneReviewResult } from "./review";
import {
  AgentRole,
  agentRoleSchema,
  type CreateSessionInput,
  type Emit,
  IpcMethod,
  type IpcOperation,
  type IpcParams,
  type ModelsConfiguration,
  modelsConfigurationSchema,
  type ProviderDefinition,
  ProviderSource,
  ReasoningMode,
  type RoleDefinition,
  RuntimeEvent,
  type RuntimeEventData,
  type RuntimePersistence,
  rolesConfigurationSchema,
  type SessionExtensions,
  validate,
  WorkspaceTool,
} from "./schemas";
import { ChildKind, type ChildRun, SubagentGroup } from "./subagents";
import {
  ChatTimer,
  configureTelemetry,
  createSessionTelemetry,
  flushTelemetry,
  hasModelPricing,
  type ModelAttempt,
  modelOutcome,
  recordModelCall,
} from "./telemetry";
import { Workspace } from "./workspace";

enum MessageRejectionReason {
  EMPTY = "Message is empty",
  INACTIVE = "Session has no active run",
}

const BUILTIN_ROLES: RoleDefinition[] = [
  { id: AgentRole.DEFAULT, title: "默认", input: ["text"] },
  { id: AgentRole.COMPACTION, title: "上下文压缩", input: ["text"] },
];
const DISCOVERY_TIMEOUT_MS = 30_000;
interface RuntimeInfo {
  providers: {
    id: string;
    auth: NonNullable<ProviderDefinition["auth"]>;
    configured: boolean;
    source: ProviderSource;
  }[];
  role_definitions: RoleDefinition[];
  roles: Record<
    string,
    { provider: string; model: string; thinkingLevel?: ResolvedModelRoleValue["thinkingLevel"] }
  >;
  role_errors: Record<string, { selector: string; error: string }>;
}
interface RuntimeCatalog extends RuntimeInfo {
  providers: (RuntimeInfo["providers"][number] & {
    api: string;
    baseUrl: string;
    models: ProviderDefinition["models"];
  })[];
  definitions: { models: ModelsConfiguration; roles: Record<string, string> };
  definition_schema: object;
  selectors: Record<string, string>;
}
export interface RunResult {
  session_id: string;
  final_message: string;
  final_message_block_ids: string[];
  steps: number;
  error: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_miss_tokens: number;
  review_passed: boolean;
  scene_review?: SceneReviewResult;
}
interface GenerationResult {
  content: string;
  model: string;
  provider: string;
  finish_reason: AssistantMessage["stopReason"];
  usage: AssistantMessage["usage"];
  error?: { code: string; message: string };
}
export interface IpcResults {
  [IpcMethod.PING]: { bun: string };
  [IpcMethod.INFO]: RuntimeInfo;
  [IpcMethod.CONFIGURE]: RuntimeInfo;
  [IpcMethod.CATALOG]: RuntimeCatalog;
  [IpcMethod.ROLES_SYNC]: RuntimeCatalog;
  [IpcMethod.MODELS_SET]: RuntimeCatalog;
  [IpcMethod.PROVIDER_SET]: RuntimeCatalog;
  [IpcMethod.PROVIDER_REMOVE]: RuntimeCatalog;
  [IpcMethod.ROLE_SET]: RuntimeCatalog;
  [IpcMethod.DISCOVER]: DiscoveryResult;
  [IpcMethod.GENERATE]: GenerationResult;
  [IpcMethod.CREATE_SESSION]: { id: string; model: string };
  [IpcMethod.RUN]: RunResult;
  [IpcMethod.MESSAGE]: { accepted: boolean; reason?: MessageRejectionReason };
  [IpcMethod.TELEMETRY_CONFIGURE]: { ok: boolean };
  [IpcMethod.CANCEL]: { ok: boolean };
  [IpcMethod.CLOSE_SESSION]: { ok: boolean };
  [IpcMethod.COMPACT]: { ok: boolean };
  [IpcMethod.LOGOUT]: { ok: boolean };
  [IpcMethod.CREDENTIALS]: { ok: boolean };
  [IpcMethod.IMPORT_CREDENTIALS]: { ok: boolean };
}
interface DiscoveryResult {
  base_url: string;
  models: DiscoveredModel[];
}
interface Configuration {
  models: string;
  roles: string;
  definitions: ModelsConfiguration;
  registry: ModelRegistry;
  allowed: Model<Api>[];
  selectors: Record<string, string>;
  roleDefinitions: Map<string, RoleDefinition>;
}
type RoleInspection = { error: string } | (ResolvedModelRoleValue & { model: Model<Api> });
const FILE_TOOLS = new Set<string>([
  WorkspaceTool.READ,
  WorkspaceTool.WRITE,
  WorkspaceTool.GREP,
  WorkspaceTool.GLOB,
  WorkspaceTool.EDIT,
]);
interface Conversation {
  owner?: Conversation;
  config: Configuration;
  run?: RunControl;
  closing?: Promise<void>;
  session: AgentSession;
  chatTimer: ChatTimer;
  role: string;
  compactionError?: string;
  workspace: Workspace;
  emit: Emit;
  group?: SubagentGroup;
  self: string;
  flush: () => Promise<void>;
  taskPrompt?: string;
  extensions: SessionExtensions;
  reviewTargets?: string[];
  reviewSceneId?: string;
  changedTargets: string[];
  failedTargets: Set<string>;
  roundFailures?: Set<string>;
}
interface RunControl {
  usage: { input: number; output: number; cacheRead: number; total: number };
  acceptingMessages: boolean;
  inbox: string[];
  generation: number;
  barrier?: Promise<void>;
  abortBarrier?: Promise<void>;
  termination?: Promise<void>;
  abortError?: unknown;
  cancelled: boolean;
  controller: AbortController;
  notification: PromiseWithResolvers<void>;
  done: PromiseWithResolvers<void>;
}

export class Runtime {
  private auth?: AuthStorage;
  private initialization?: Promise<void>;
  private persistenceError?: Error;
  private config?: Configuration;
  private sessions = new Map<string, Conversation>();
  private generations = new Map<string, AbortController>();
  private opening = new Set<string>();
  private roleDefinitions = new Map<string, RoleDefinition>();
  private configurationQueue = Promise.resolve();
  constructor(
    private root: string,
    private persistence?: RuntimePersistence,
    private callback?: RuntimeCallback,
    registeredRoles: RoleDefinition[] = BUILTIN_ROLES,
  ) {
    this.roleDefinitions = this.buildRoles(registeredRoles);
  }
  private buildRoles(definitions: RoleDefinition[]) {
    const roles = new Map<string, RoleDefinition>();
    for (const definition of definitions) {
      if (roles.has(definition.id)) throw new Error(`Duplicate role: ${definition.id}`);
      roles.set(definition.id, definition);
    }
    for (const definition of BUILTIN_ROLES) roles.set(definition.id, definition);
    return roles;
  }
  private lastAssistant(conversation: Conversation) {
    return conversation.session.messages.findLast((message) => message.role === "assistant");
  }
  private finalText(last: AgentSession["messages"][number] | undefined): string {
    return last?.role === "assistant"
      ? last.content
          .filter((part) => part.type === "text")
          .map((part) => part.text)
          .join("\n")
      : "";
  }
  private async message(params: IpcParams[IpcMethod.MESSAGE]) {
    const conversation = this.sessions.get(params.session_id);
    const control = conversation?.run;
    const text = params.message;
    if (!text.trim()) return { accepted: false, reason: MessageRejectionReason.EMPTY };
    if (
      !control &&
      conversation?.owner?.run?.acceptingMessages &&
      conversation.group?.wake(conversation.self, text)
    )
      return { accepted: true };
    if (!conversation || !control?.acceptingMessages || control.cancelled || conversation.closing)
      return { accepted: false, reason: MessageRejectionReason.INACTIVE };
    ++control.generation;
    control.notification.resolve();
    return this.queueRunOperation(control, async () => {
      if (control.cancelled || !control.acceptingMessages)
        return { accepted: false, reason: MessageRejectionReason.INACTIVE };
      const admitted = await conversation.session.joinActiveTurn(text, undefined, {
        queue: "steering",
      });
      if (control.cancelled) return { accepted: false, reason: MessageRejectionReason.INACTIVE };
      if (admitted) void this.abortTurn(conversation, control);
      else control.inbox.push(text);
      if (conversation.self === "main") conversation.group?.interruptWait();
      control.notification.resolve();
      return { accepted: true };
    });
  }

  private queueRunOperation<T>(control: RunControl, operation: () => Promise<T>): Promise<T> {
    const result = (control.barrier ?? Promise.resolve()).then(operation);
    const barrier = result.then(
      () => {},
      (error) => {
        control.abortError ??= error;
      },
    );
    control.barrier = barrier;
    void barrier.then(() => {
      if (control.barrier === barrier) control.barrier = undefined;
      control.notification.resolve();
    });
    return result;
  }

  private abortTurn(conversation: Conversation, control: RunControl): Promise<void> {
    if (!control.abortBarrier) {
      const barrier = this.queueRunOperation(control, async () => {
        if (!control.cancelled)
          await conversation.session.abort({
            reason: USER_INTERRUPT_LABEL,
            deliverQueuedMessages: true,
          });
      });
      control.abortBarrier = barrier;
      void barrier.then(
        () => {
          if (control.abortBarrier === barrier) control.abortBarrier = undefined;
        },
        () => {
          if (control.abortBarrier === barrier) control.abortBarrier = undefined;
        },
      );
    }
    return control.abortBarrier;
  }

  private async settleRun(conversation: Conversation, control: RunControl): Promise<void> {
    for (;;) {
      await control.barrier;
      if (control.abortError) throw control.abortError;
      await conversation.session.waitForIdle();
      if (!control.barrier) return;
    }
  }

  private stopRun(conversation: Conversation, control: RunControl): Promise<void> {
    control.acceptingMessages = false;
    control.cancelled = true;
    control.inbox.length = 0;
    control.controller.abort();
    control.notification.resolve();
    // Withdraw input already claimed by the loop before abort can restore it.
    conversation.session.clearQueue({ forInterrupt: true });
    conversation.session.agent.clearAllQueues();
    control.termination ??= Promise.all([
      this.queueRunOperation(control, async () => {
        conversation.session.clearQueue({ forInterrupt: true });
        conversation.session.agent.clearAllQueues();
        await conversation.session.abort();
        await conversation.session.waitForIdle();
      }),
      conversation.self === "main" ? conversation.group?.close() : undefined,
    ]).then(() => {});
    return control.termination;
  }

  private async terminate(conversation: Conversation): Promise<void> {
    const control = conversation.run;
    if (control) {
      await this.stopRun(conversation, control);
      await control.done.promise;
    } else {
      conversation.session.clearQueue({ forInterrupt: true });
      conversation.session.agent.clearAllQueues();
      await Promise.all([
        conversation.session.abort(),
        conversation.self === "main" ? conversation.group?.close() : undefined,
      ]);
      await conversation.session.waitForIdle();
    }
  }

  private async initialize() {
    this.initialization ??= (async () => {
      await mkdir(this.root, { recursive: true, mode: 0o700 });
      this.auth = await AuthStorage.create(path.join(this.root, "credentials.db"));
      await this.auth.credentials.reload();
      for (const [provider, credential] of Object.entries(this.persistence?.credentials ?? {})) {
        await this.auth.credentials.set(provider, credential);
      }
      if (this.persistence) {
        const persistence = this.persistence;
        const auth = this.auth;
        // Keep this listener for the pool lifetime: close can finish after an OAuth exchange.
        this.auth.credentials.onGeneration(() => {
          try {
            persistence.save({ credentials: auth.credentials.all() });
          } catch (error) {
            // The SDK isolates listener errors. Fail IPC requests instead of losing a saved token.
            this.persistenceError ??= new Error("Credential persistence failed", { cause: error });
          }
        });
      }
      const models = this.persistence?.models ?? {
        providers: {
          deepseek: {
            baseUrl: "https://api.deepseek.com",
            api: "openai-completions",
            auth: "apiKey",
            models: [
              {
                id: "deepseek-flash",
                input: ["text", "image"],
                reasoning: true,
                contextWindow: 1000000,
                maxTokens: 384000,
              },
            ],
          },
        },
      };
      const roles = this.persistence?.roles ?? { default: "deepseek/deepseek-flash:high" };
      const config = await this.configuration(
        Bun.YAML.stringify(models),
        Bun.YAML.stringify(roles),
      );
      const savedRoles = this.persistence?.roles;
      const changedRoles =
        !savedRoles ||
        Object.keys(savedRoles).length !== this.roleDefinitions.size ||
        [...this.roleDefinitions.keys()].some(
          (role) => savedRoles[role] !== config.selectors[role],
        );
      await this.storeConfiguration(config, !this.persistence?.models || changedRoles);
    })();
    await this.initialization;
  }

  private async requestModel(model: Model<Api>, sessionId: string): Promise<Model<Api>> {
    if (!model.baseUrl.startsWith("https://opencode.ai/inference/go/")) return model;
    // biome-ignore lint/style/noNonNullAssertion: Initialization opens auth before model requests.
    const credential = await this.auth!.oauth.access(model.provider, sessionId);
    if (!credential?.orgId) throw new Error("OpenCode organization is missing; sign in again");
    return {
      ...model,
      headers: {
        ...model.headers,
        "x-opencode-org-id": credential.orgId,
        "x-opencode-session": sessionId,
        "x-session-affinity": sessionId,
        "X-Session-Id": sessionId,
        "x-opencode-session-id": sessionId,
      },
    };
  }

  private async configuration(
    models: string,
    roles: string,
    roleDefinitions = this.roleDefinitions,
  ): Promise<Configuration> {
    const parsed = validate(modelsConfigurationSchema, Bun.YAML.parse(models), "models.yml");
    const supplied = validate(rolesConfigurationSchema, Bun.YAML.parse(roles), "roles.yml");
    const selectors: Record<string, string> = {};
    for (const [role, definition] of roleDefinitions) {
      const value = Object.hasOwn(supplied, role)
        ? supplied[role]
        : (definition.default_selector ?? "@default");
      selectors[role] = validate(agentRoleSchema, value, `role ${role}`);
    }
    for (const [provider, value] of Object.entries(parsed.providers)) {
      if (
        "baseUrl" in value &&
        String(value.baseUrl).startsWith("https://opencode.ai/inference/go/")
      )
        registerOpenCode(provider);
    }
    const roleLookup = { getModelRole: (role: string) => selectors[role] };
    const aliases = new Map<string, string[]>();
    const modelPatterns = new Map<string, string>();
    for (const [role, selector] of Object.entries(selectors)) {
      const targets: string[] = [];
      for (const part of selector.split(",")) {
        const pattern = part.trim();
        // biome-ignore lint/suspicious/noControlCharactersInRegex: Reject control characters in selectors.
        if (!pattern || /^\/|\/$|[\u0000-\u001f\u007f]/.test(pattern))
          throw new Error(`Invalid selector for ${role}: ${JSON.stringify(selector)}`);
        if (/^(?:@|pi\/|\*(?::|$))/.test(pattern)) {
          const target = resolveExplicitModelRole(pattern, roleLookup);
          if (!target || !roleDefinitions.has(target))
            throw new Error(`Invalid role alias for ${role}: ${pattern}`);
          targets.push(target);
        } else if (pattern.includes(":")) {
          modelPatterns.set(pattern, role);
        }
      }
      aliases.set(role, targets);
    }
    const visiting = new Set<string>();
    const visited = new Set<string>();
    const visitRole = (role: string) => {
      if (visiting.has(role))
        throw new Error(`Invalid role alias cycle: ${[...visiting, role].join(" -> ")}`);
      if (visited.has(role)) return;
      visiting.add(role);
      for (const target of aliases.get(role) ?? []) visitRole(target);
      visiting.delete(role);
      visited.add(role);
    };
    for (const role of aliases.keys()) visitRole(role);
    const candidate = path.join(this.root, `models-${crypto.randomUUID()}.yml`);
    const registryInput = structuredClone(parsed);
    for (const provider of Object.values(registryInput.providers)) {
      // The SDK requires an inline key for apiKey mode. Project storage resolves it per request.
      if ((provider.auth ?? "apiKey") === "apiKey" && !provider.apiKey) provider.auth = "oauth";
    }
    await writeFile(candidate, Bun.YAML.stringify(registryInput), { mode: 0o600 });
    const settings = Settings.isolated({ modelRoles: selectors });
    // biome-ignore lint/style/noNonNullAssertion: Initialization opens auth before configuration.
    const registry = new ModelRegistry(this.auth!, candidate, {
      settings,
      cacheDbPath: path.join(this.root, "models.db"),
    });
    if (registry.getError())
      throw new Error("Invalid models.yml: provider or model configuration failed validation");
    const allowed = Object.entries(parsed.providers).flatMap(([provider, value]) =>
      value.models.map((m) => {
        const model = registry.find(provider, m.id);
        if (!model) throw new Error(`Invalid model: ${provider}/${m.id}`);
        return model;
      }),
    );
    for (const [pattern, role] of modelPatterns) {
      const { warning } = resolveModelRoleValue(pattern, allowed);
      if (warning) throw new Error(`Invalid selector for ${role}: ${warning}`);
    }
    return {
      models: Bun.YAML.stringify(parsed, null, 2),
      roles: Bun.YAML.stringify(selectors, null, 2),
      definitions: parsed,
      registry,
      allowed,
      selectors,
      roleDefinitions,
    };
  }

  private inspectRole(
    config: Configuration,
    role: string,
    selector = config.selectors[role],
  ): RoleInspection {
    const definition = config.roleDefinitions.get(role);
    if (!definition) return { error: `Unknown role: ${role}` };
    if (!config.allowed.length)
      return { error: "No providers configured. Add a provider in LLM settings." };
    const result = resolveModelRoleValue(selector, config.allowed, {
      roleLookup: { getModelRole: (name: string) => config.selectors[name] },
    });
    if (result.warning) return { error: result.warning };
    if (!result.model) return { error: "No configured model matches the selector." };
    for (const input of definition.input) {
      if (!result.model.input.includes(input))
        return {
          error: `Model ${result.model.provider}/${result.model.id} does not support ${input} input.`,
        };
    }
    return { ...result, model: result.model };
  }

  private roleError(role: string, selector: string, error: string) {
    return new Error(`Role ${role} (${selector}): ${error}`);
  }

  private resolve(config: Configuration, role: string, selectorOverride?: string) {
    const selector = selectorOverride?.trim() || config.selectors[role];
    const result = this.inspectRole(config, role, selector);
    if ("error" in result) throw this.roleError(role, selector, result.error);
    return result;
  }

  private roleStatus(config: Configuration) {
    const roles: Record<
      string,
      { provider: string; model: string; thinkingLevel?: ResolvedModelRoleValue["thinkingLevel"] }
    > = {};
    const role_errors: Record<string, { selector: string; error: string }> = {};
    for (const role of this.roleDefinitions.keys()) {
      const result = this.inspectRole(config, role);
      if ("error" in result) {
        role_errors[role] = { selector: config.selectors[role], error: result.error };
      } else {
        roles[role] = {
          provider: result.model.provider,
          model: result.model.id,
          thinkingLevel: result.thinkingLevel,
        };
      }
    }
    return { roles, role_errors };
  }

  private async load() {
    await this.initialize();
    // biome-ignore lint/style/noNonNullAssertion: Initialization stores config before it resolves.
    return this.config!;
  }

  /** Write a validated configuration atomically, restoring the previous files on failure. */
  private async storeConfiguration(config: Configuration, persist = true) {
    const previous = this.config;
    const entries = [
      ["models.yml", config.models],
      ["roles.yml", config.roles],
    ];
    try {
      for (const [name, text] of entries) {
        await writeFile(path.join(this.root, `${name}.tmp`), text, { mode: 0o600 });
      }
      for (const [name] of entries) {
        await rename(path.join(this.root, `${name}.tmp`), path.join(this.root, name));
      }
    } catch (error) {
      if (previous) {
        await writeFile(path.join(this.root, "models.yml"), previous.models, { mode: 0o600 });
        await writeFile(path.join(this.root, "roles.yml"), previous.roles, { mode: 0o600 });
      }
      throw error;
    }
    this.roleDefinitions = config.roleDefinitions;
    this.config = config;
    if (persist) {
      this.persistence?.save({
        settings: {
          models: structuredClone(config.definitions),
          roles: config.selectors,
        },
      });
    }
  }

  /** Parsed models.yml and roles.yml of the active configuration. */
  private async definitions() {
    const config = await this.load();
    return {
      config,
      models: structuredClone(config.definitions),
      roles: config.selectors,
    };
  }

  private providerStatus(id: string, provider: ProviderDefinition) {
    const auth = provider.auth ?? "apiKey";
    return {
      id,
      auth,
      configured:
        auth === "none" || !!provider.apiKey || Boolean(this.auth?.credentials.list(id).length),
      source: provider.apiKey ? ProviderSource.CONFIG : ProviderSource.PROJECT,
    };
  }

  /** Structured configuration view for the settings UI. */
  private async catalog() {
    const { config, models, roles } = await this.definitions();
    const providers = Object.entries(models.providers).map(([id, provider]) => ({
      ...this.providerStatus(id, provider),
      api: String(provider.api ?? "openai-completions"),
      baseUrl: String(provider.baseUrl ?? ""),
      models: provider.models,
    }));
    return {
      providers,
      role_definitions: [...this.roleDefinitions.values()],
      definitions: { models, roles },
      definition_schema: getModelsConfigSchema().in.toJsonSchema(),
      selectors: config.selectors,
      ...this.roleStatus(config),
    };
  }

  /** Validate and persist an edited configuration, then report the new catalog. */
  private async applyEdited(models: ModelsConfiguration, roles: Record<string, string>) {
    const config = await this.configuration(
      Bun.YAML.stringify(models, null, 2),
      Bun.YAML.stringify(roles, null, 2),
    );
    await this.storeConfiguration(config);
    return this.catalog();
  }

  private async discover(provider: string) {
    const config = await this.load();
    const definition = config.definitions.providers[provider];
    if (!definition) throw new Error(`Unknown provider: ${provider}`);
    const baseUrl = String(definition.baseUrl ?? "").replace(/\/+$/, "");
    return { base_url: baseUrl, models: await this.fetchModels(provider, baseUrl) };
  }

  /** Read the endpoint's model list with the provider's stored credential. */
  private async fetchModels(provider: string, baseUrl: string) {
    if (!baseUrl) throw new Error("Provider has no base URL to discover models from");
    const headers: Record<string, string> = { accept: "application/json" };
    // biome-ignore lint/style/noNonNullAssertion: Discovery follows configuration initialization.
    const key = await this.auth!.keys.get(provider);
    if (key) headers.authorization = `Bearer ${key}`;
    const response = await fetch(`${baseUrl}/models`, {
      headers,
      signal: AbortSignal.timeout(DISCOVERY_TIMEOUT_MS),
    });
    if (!response.ok) throw new Error(`Model discovery failed: HTTP ${response.status}`);
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw new Error("Model discovery failed: response is not JSON");
    }
    return normalizeModels(body);
  }

  private async info() {
    const config = await this.load();
    const providers = Object.entries(config.definitions.providers).map(([id, provider]) =>
      this.providerStatus(id, provider),
    );
    return {
      providers,
      role_definitions: [...this.roleDefinitions.values()],
      ...this.roleStatus(config),
    };
  }

  async dispatch<M extends IpcMethod>(
    method: M,
    params: IpcParams[M],
    emit: Emit,
  ): Promise<IpcResults[M]> {
    if (this.persistenceError) throw this.persistenceError;
    const operation = [method, params] as IpcOperation;
    const dispatch = () => this.dispatchRequest(...operation, emit);
    let pending: Promise<unknown>;
    switch (method) {
      case IpcMethod.CONFIGURE:
      case IpcMethod.ROLES_SYNC:
      case IpcMethod.PROVIDER_SET:
      case IpcMethod.PROVIDER_REMOVE:
      case IpcMethod.MODELS_SET:
      case IpcMethod.ROLE_SET:
        pending = this.configurationQueue.then(dispatch);
        this.configurationQueue = pending.then(
          () => {},
          () => {},
        );
        break;
      default:
        pending = dispatch();
    }
    const result = await pending;
    if (this.persistenceError) throw this.persistenceError;
    return result as IpcResults[M];
  }

  private async dispatchRequest(...[method, params, emit]: [...IpcOperation, emit: Emit]) {
    if (method === IpcMethod.TELEMETRY_CONFIGURE) {
      await configureTelemetry(params);
      return { ok: true };
    }
    if (method === IpcMethod.COMPACT) {
      const compactConversation = this.sessions.get(params.session_id);
      if (!compactConversation) throw new Error(`Unknown session: ${params.session_id}`);
      if (compactConversation.compactionError) throw new Error(compactConversation.compactionError);
      await compactConversation.session.compact();
      return { ok: true };
    }
    if (method === IpcMethod.MESSAGE) return this.message(params);
    if (method === IpcMethod.CANCEL || method === IpcMethod.CLOSE_SESSION) {
      const conversation = this.sessions.get(params.session_id);
      if (conversation?.run) void this.stopRun(conversation, conversation.run).catch(() => {});
    }
    if (method !== IpcMethod.RUN) await this.initialize();
    if (method === IpcMethod.PING) return { bun: Bun.version };
    if (method === IpcMethod.GENERATE) {
      const id = params.session_id ?? crypto.randomUUID();
      const controller = new AbortController();
      this.generations.set(id, controller);
      try {
        const config = await this.load();
        controller.signal.throwIfAborted();
        const role = params.role ?? AgentRole.DEFAULT;
        const resolved = this.resolve(config, role, params.selector);
        const resolvedFull = `${resolved.model.provider}/${resolved.model.id}`;
        const resolvedUnprefixed = `${resolved.model.provider.replace(/^u[A-Za-z0-9-]+_/, "")}/${resolved.model.id}`;
        if (
          (params.expected_model !== undefined &&
            params.expected_model !== resolvedFull &&
            params.expected_model !== resolvedUnprefixed) ||
          (params.expected_reasoning !== undefined &&
            params.expected_reasoning !== (resolved.thinkingLevel ?? null))
        ) {
          throw new Error("该任务的模型或思考级别已变更，请重新发起。");
        }
        const deadline = params.timeout_ms ? AbortSignal.timeout(params.timeout_ms) : undefined;
        const signal = deadline
          ? AbortSignal.any([controller.signal, deadline])
          : controller.signal;
        try {
          const classId = params.class_id ?? null;
          const userId = params.user_id ?? null;
          return await generate(
            await this.requestModel(resolved.model, id),
            config.registry.resolver(resolved.model, id),
            {
              ...params,
              ...(resolved.thinkingLevel
                ? {
                    reasoning:
                      resolved.thinkingLevel === "off"
                        ? ReasoningMode.OFF
                        : resolved.thinkingLevel === "auto" || resolved.thinkingLevel === "inherit"
                          ? ReasoningMode.AUTO
                          : resolved.thinkingLevel,
                  }
                : {}),
            },
            emit,
            signal,
            (attempt) =>
              recordModelCall({
                ...attempt,
                operation: "chat",
                role,
                classId,
                userId,
                provider: resolved.model.provider,
                requestedModel: resolved.model.id,
                priced: hasModelPricing(resolved.model),
              }),
          );
        } catch (error) {
          if (deadline?.aborted && !controller.signal.aborted) {
            return {
              content: "",
              provider: resolved.model.provider,
              model: resolved.model.id,
              finish_reason: "aborted",
              usage: {
                input: 0,
                output: 0,
                cacheRead: 0,
                cacheWrite: 0,
                totalTokens: 0,
                cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
              },
              error: { code: "generation_timeout", message: "Model request deadline exceeded" },
            };
          }
          throw error;
        }
      } finally {
        this.generations.delete(id);
      }
    }
    if (method === IpcMethod.ROLES_SYNC) {
      const config = await this.load();
      await this.storeConfiguration(
        await this.configuration(
          config.models,
          Bun.YAML.stringify(params.selectors ?? config.selectors),
          this.buildRoles(params.roles),
        ),
      );
      return this.catalog();
    }
    if (method === IpcMethod.CONFIGURE) {
      const config = await this.configuration(
        typeof params.models === "string" ? params.models : Bun.YAML.stringify(params.models),
        typeof params.roles === "string" ? params.roles : Bun.YAML.stringify(params.roles),
      );
      if (!params.allow_unresolved_roles) {
        for (const role of config.roleDefinitions.keys()) this.resolve(config, role);
      }
      await this.storeConfiguration(config);
      return this.info();
    }
    if (method === IpcMethod.CATALOG) return this.catalog();
    if (method === IpcMethod.DISCOVER) return this.discover(params.provider);
    if (method === IpcMethod.MODELS_SET) {
      const provider = params.provider;
      const { models, roles } = await this.definitions();
      const definition = models.providers[provider];
      if (!definition) throw new Error(`Unknown provider: ${provider}`);
      const next = params.models;
      if (!next.length) throw new Error("至少保留一个模型");
      definition.models = next;
      return this.applyEdited(models, roles);
    }
    if (method === IpcMethod.PROVIDER_SET) {
      const id = params.id;
      const { models, roles } = await this.definitions();
      const existing = models.providers[id];
      if ("definition" in params) {
        models.providers = {
          ...models.providers,
          [id]: params.definition,
        };
        return this.applyEdited(models, roles);
      }
      const patch: ProviderDefinition = { ...existing, models: existing?.models ?? [] };
      if (params.base_url !== undefined) patch.baseUrl = params.base_url.trim().replace(/\/+$/, "");
      if (params.api !== undefined) patch.api = params.api;
      if (params.auth !== undefined) patch.auth = params.auth;
      if (!patch.models.length) {
        // A provider is only usable with models; take them from the endpoint.
        const discovered = await this.fetchModels(id, patch.baseUrl ?? "");
        if (!discovered.length) throw new Error("端点没有返回任何模型");
        patch.models = discovered;
      }
      models.providers = { ...models.providers, [id]: patch };
      return this.applyEdited(models, roles);
    }
    if (method === IpcMethod.PROVIDER_REMOVE) {
      const provider = params.provider;
      const { config, models, roles } = await this.definitions();
      if (!models.providers[provider]) throw new Error(`Unknown provider: ${provider}`);
      const defaultRole = this.inspectRole(config, AgentRole.DEFAULT);
      if (
        Object.keys(models.providers).length > 1 &&
        "model" in defaultRole &&
        defaultRole.model.provider === provider
      )
        throw new Error("请先把默认角色切换到其他模型");
      delete models.providers[provider];
      return this.applyEdited(models, roles);
    }
    if (method === IpcMethod.ROLE_SET) {
      const role = params.role;
      if (!this.roleDefinitions.has(role)) throw new Error(`Unknown role: ${role}`);
      const previous = await this.load();
      const selector = params.selector;
      const next = await this.configuration(
        previous.models,
        Bun.YAML.stringify({ ...previous.selectors, [role]: selector }),
      );
      this.resolve(next, role);
      for (const dependent of this.roleDefinitions.keys()) {
        if (dependent === role) continue;
        const result = this.inspectRole(next, dependent);
        if ("error" in result && "model" in this.inspectRole(previous, dependent))
          throw this.roleError(dependent, next.selectors[dependent], result.error);
      }
      await this.storeConfiguration(next);
      return this.catalog();
    }
    if (method === IpcMethod.CREDENTIALS || method === IpcMethod.IMPORT_CREDENTIALS) {
      // biome-ignore lint/style/noNonNullAssertion: Dispatch waits for auth initialization.
      const auth = this.auth!;
      if (method === IpcMethod.CREDENTIALS)
        await auth.credentials.set(params.provider, { type: "api_key", key: params.key });
      else await auth.credentials.set(params.provider, params.credential);
      return { ok: true };
    }
    if (method === IpcMethod.LOGOUT) {
      // biome-ignore lint/style/noNonNullAssertion: Dispatch waits for auth initialization.
      await this.auth!.credentials.remove(params.provider);
      return { ok: true };
    }
    if (method === IpcMethod.INFO) return this.info();
    if (method === IpcMethod.CREATE_SESSION) return this.createSession(params, emit);
    const id = params.session_id;
    const generation = this.generations.get(id);
    if (method === IpcMethod.CANCEL && generation) {
      generation.abort();
      return { ok: true };
    }
    const conversation = this.sessions.get(id);
    if ((method === IpcMethod.CANCEL || method === IpcMethod.CLOSE_SESSION) && !conversation)
      return { ok: true };
    if (!conversation) throw new Error(`Unknown session: ${id}`);
    if (method === IpcMethod.CANCEL) {
      await this.terminate(conversation);
      return { ok: true };
    }
    if (method === IpcMethod.CLOSE_SESSION) {
      conversation.closing ??= (async () => {
        await this.terminate(conversation);
        try {
          await conversation.session.dispose();
        } finally {
          if (conversation.workspace !== conversation.owner?.workspace)
            await rm(conversation.workspace.cwd, { recursive: true, force: true });
          this.sessions.delete(id);
        }
      })();
      await conversation.closing;
      return { ok: true };
    }
    if (method === IpcMethod.RUN) {
      if (conversation.run || conversation.closing)
        throw new Error(`Session already has an active run: ${id}`);
      const control: RunControl = {
        usage: { input: 0, output: 0, cacheRead: 0, total: 0 },
        acceptingMessages: true,
        inbox: [],
        generation: 0,
        cancelled: false,
        controller: new AbortController(),
        notification: Promise.withResolvers<void>(),
        done: Promise.withResolvers<void>(),
      };
      conversation.run = control;
      conversation.emit = emit;
      let steps = 0;
      const stopExecution = observeExecution(conversation.session, emit, id);
      const usageTotals = control.usage;
      const toolCalls: ToolCallRecord[] = [];
      const diagramReview =
        conversation.reviewSceneId === undefined && conversation.reviewTargets
          ? {
              changedTargets: conversation.changedTargets,
              failedTargets: [...conversation.failedTargets].filter(
                (file) =>
                  conversation.reviewTargets?.includes(file) &&
                  !conversation.changedTargets.includes(file),
              ),
              toolCalls,
            }
          : undefined;
      const pendingTools = new Map<string, Pick<ToolCallRecord, "name" | "arguments">>();
      const unsubscribe = conversation.session.subscribe((event) => {
        const base = { session_id: id, step: steps };
        if (event.type === "message_end" && event.message.role === "assistant") {
          conversation.chatTimer.finish(event.message, control.controller.signal);
          const usage = event.message.usage;
          usageTotals.input += usage.input;
          usageTotals.output += usage.output;
          usageTotals.cacheRead += usage.cacheRead;
          usageTotals.total += usage.totalTokens;
        }
        if (event.type === "turn_start") {
          ++steps;
        }
        if (event.type === "message_update") {
          const change = event.assistantMessageEvent;
          if (change.type === "text_delta")
            emit(RuntimeEvent.DELTA, { ...base, text: change.delta, delta: change.delta });
          if (change.type === "thinking_delta")
            emit(RuntimeEvent.REASONING, { ...base, text: change.delta, delta: change.delta });
        }
        if (event.type === "tool_execution_start") {
          pendingTools.set(event.toolCallId, { name: event.toolName, arguments: event.args });
          emit(RuntimeEvent.TOOL_CALL, {
            ...base,
            name: event.toolName,
            arguments: event.args,
            tool_call_id: event.toolCallId,
          });
        }
        if (event.type === "tool_execution_end") {
          const result = withoutToolImages(event.result);
          const call = pendingTools.get(event.toolCallId);
          if (call) {
            toolCalls.push({ ...call, result });
            pendingTools.delete(event.toolCallId);
          }
          emit(RuntimeEvent.TOOL_RESULT, {
            ...base,
            name: event.toolName,
            result,
            tool_call_id: event.toolCallId,
          });
        }
      });
      try {
        emit(RuntimeEvent.RUN_READY, { session_id: id });
        const { group, self } = conversation;
        const owned = self === "main" ? group : undefined;
        const pending = () => owned?.hasPending() || group?.hasMail(self);
        const task = [conversation.taskPrompt, params.instruction].filter(Boolean).join("\n\n");
        let prompts = [task, ...(params.follow_ups ?? [])];
        let sceneReview: SceneReviewResult | undefined;
        conversation.taskPrompt = undefined;
        for (;;) {
          if (owned?.review?.options.sceneId !== undefined) await owned.waitForReview();
          await this.settleRun(conversation, control);
          if (control.cancelled) throw new Error("Agent run cancelled");
          if (control.inbox.length) {
            prompts.push(...control.inbox.splice(0));
          }
          const delivery = prompts.length
            ? undefined
            : group?.hasMail(self)
              ? group.drain(self)
              : owned?.take();
          if (prompts.length || delivery) {
            const generation = control.generation;
            try {
              if (delivery) {
                await conversation.session.prompt(JSON.stringify(delivery), {
                  synthetic: true,
                  userInitiated: false,
                  expandPromptTemplates: false,
                  runCommands: false,
                });
              } else {
                const [prompt, ...followUps] = prompts;
                await conversation.session.prompt(prompt, {
                  expandPromptTemplates: false,
                  runCommands: false,
                  synthetic: params.synthetic && prompt === task,
                  userInitiated: !(params.synthetic && prompt === task),
                  followUps,
                });
              }
            } catch (error) {
              conversation.chatTimer.finish(undefined, control.controller.signal, error);
              const last = this.lastAssistant(conversation);
              const aborted =
                (error instanceof Error && error.name === "AbortError") ||
                (last?.role === "assistant" && last.stopReason === "aborted");
              if (control.cancelled || generation === control.generation || !aborted) throw error;
            } finally {
              conversation.chatTimer.finish(undefined, control.controller.signal);
            }
            await this.settleRun(conversation, control);
            await conversation.workspace.exclusive(conversation.flush);
            const last = this.lastAssistant(conversation);
            if (last?.role === "assistant" && last.stopReason === "error")
              throw new Error(last.errorMessage ?? "Model run failed");
            if (control.cancelled) throw new Error("Agent run cancelled");
            if (
              last?.role === "assistant" &&
              last.stopReason === "aborted" &&
              generation === control.generation
            )
              throw new Error(last.errorMessage ?? "Model run aborted");
            prompts = [];
            if (control.inbox.length) continue;
          }
          if (group?.hasMail(self)) continue;
          if (owned?.hasPending()) {
            const notification = control.notification;
            const waiter = new AbortController();
            try {
              await Promise.race([owned.waitForPending(waiter.signal), notification.promise]);
            } finally {
              waiter.abort();
              if (control.notification === notification)
                control.notification = Promise.withResolvers<void>();
            }
            continue;
          }
          const generation = control.generation;
          await conversation.workspace.exclusive(conversation.flush);
          const reviewSatisfied = owned?.review?.satisfied() ?? true;
          if (control.cancelled) throw new Error("Agent run cancelled");
          if (
            generation !== control.generation ||
            control.inbox.length ||
            control.barrier ||
            pending()
          )
            continue;
          if (!reviewSatisfied) {
            prompts = [
              owned?.review?.options.sceneId !== undefined
                ? "The current scene needs review. Address blocking findings. Call request_review for the current saved files."
                : "Call request_review for the saved files. Address the findings and obtain a passing review.",
            ];
            continue;
          }
          sceneReview = owned?.review?.sceneResult();
          const replan = sceneReview?.report.route === "replan" && !sceneReview.stale;
          const hooks = conversation.extensions.completion_hooks;
          if (conversation.reviewTargets || hooks?.length) {
            const reasons = await completionHooks(
              this.finalText(this.lastAssistant(conversation)),
              conversation.reviewTargets,
              (replan
                ? hooks?.filter((hook) => hook.owner !== "manim-video" || hook.id !== "verify")
                : hooks) ?? [],
              async (name) => {
                if (!this.callback) throw new Error("Runtime callback handler is unavailable");
                return (await this.callback(
                  {
                    session_id: id,
                    role: conversation.role,
                    kind: "completion_hook",
                    name,
                    arguments: {
                      text: this.finalText(this.lastAssistant(conversation)),
                      tool_calls: toolCalls,
                      workspace: Object.fromEntries(conversation.workspace.entries(true)),
                    },
                  },
                  control.controller.signal,
                )) as CompletionHookResult | null;
              },
              diagramReview,
              conversation.reviewSceneId,
            );
            if (control.cancelled) throw new Error("Agent run cancelled");
            if (
              generation !== control.generation ||
              control.inbox.length ||
              control.barrier ||
              pending()
            )
              continue;
            if (reasons.length) {
              prompts = [reasons.join("\n\n")];
              continue;
            }
            if (diagramReview && conversation.reviewTargets)
              conversation.roundFailures = diagramStatus(
                conversation.reviewTargets,
                diagramReview,
              ).failed;
          }
          control.acceptingMessages = false;
          break;
        }
        const messages = conversation.session.messages;
        const last = messages.findLast((message) => message.role === "assistant");
        const text = this.finalText(last);
        const error =
          last?.role === "assistant" && last.stopReason !== "stop"
            ? (last.errorMessage ?? `Model run did not finish: ${last.stopReason}`)
            : "";
        emit(RuntimeEvent.MESSAGE, { session_id: id, role: "assistant", content: text });
        return {
          session_id: id,
          final_message: text,
          final_message_block_ids: stopExecution.finalTextBlockIds(),
          steps,
          error,
          total_tokens: usageTotals.total,
          input_tokens: usageTotals.input,
          output_tokens: usageTotals.output,
          cache_read_tokens: usageTotals.cacheRead,
          cache_miss_tokens: Math.max(0, usageTotals.input - usageTotals.cacheRead),
          review_passed:
            !sceneReview || (!sceneReview.stale && sceneReview.report.route === "pass"),
          ...(sceneReview && { scene_review: sceneReview }),
        };
      } catch (error) {
        await this.stopRun(conversation, control);
        throw control.abortError ?? error;
      } finally {
        control.acceptingMessages = false;
        conversation.run = undefined;
        control.done.resolve();
        stopExecution();
        unsubscribe();
      }
    }
    throw new Error(`Unknown runtime method: ${method}`);
  }

  private async runChild(
    parent: CreateSessionInput,
    request: ChildRun,
    signal: AbortSignal,
  ): Promise<RunResult> {
    const owner = this.sessions.get(parent.id);
    if (!owner) throw new Error(`Unknown session: ${parent.id}`);
    const child = `${parent.id}-${request.id}`;
    const operation = request.kind === ChildKind.REVIEW ? request.operation : undefined;
    const options = operation ? parent.meta?.review : parent.meta?.assistant;
    if (!options) throw new Error(`Missing configuration for ${request.kind}`);
    const role = options.role;
    const event = (data: RuntimeEventData) =>
      owner.emit(RuntimeEvent.SUBAGENT, {
        ...data,
        session_id: parent.id,
        child_id: child,
        role,
        ...(operation && { round: operation.round, stale: operation.isStale() }),
      });
    const emit: Emit = (name, data) => event({ ...data, event: name });
    signal.throwIfAborted();
    let output: RunResult | undefined;
    const abort = () => {
      const member = this.sessions.get(child);
      if (member?.run) void this.stopRun(member, member.run);
    };
    signal.addEventListener("abort", abort, { once: true });
    try {
      event({ finished: false });
      const existing = this.sessions.get(child);
      if (existing && operation) {
        await existing.workspace.initialize(operation.files, Object.keys(operation.files));
        existing.reviewTargets = operation.targets;
        existing.reviewSceneId = parent.meta?.review?.sceneId;
        existing.changedTargets = operation.changedTargets;
      } else if (!existing) {
        await this.createSession(
          {
            id: child,
            role,
            class_id: parent.class_id,
            user_id: parent.user_id,
            prompt: options.system,
            ...(operation
              ? {
                  files: operation.files,
                  readonly: Object.keys(operation.files),
                  tools: [WorkspaceTool.READ, WorkspaceTool.GREP, WorkspaceTool.GLOB],
                  extensions: parent.extensions?.reviewer,
                  meta: {
                    review_targets: operation.targets,
                    review_scene_id: parent.meta?.review?.sceneId,
                    changed_targets: operation.changedTargets,
                  },
                }
              : {
                  tools: parent.tools?.filter((name) => FILE_TOOLS.has(name)),
                  extensions: parent.extensions?.assistant,
                }),
          },
          emit,
          { owner, address: request.id, shared: !operation },
        );
      }
      signal.throwIfAborted();
      output = await this.dispatch(
        IpcMethod.RUN,
        {
          session_id: child,
          instruction: request.instruction,
          synthetic: request.kind === ChildKind.ASSISTANT && request.resumed,
        },
        emit,
      );
      const usage = owner.run?.usage;
      if (usage) {
        usage.input += output.input_tokens;
        usage.output += output.output_tokens;
        usage.cacheRead += output.cache_read_tokens;
        usage.total += output.total_tokens;
      }
      signal.throwIfAborted();
      if (output.error) throw new Error(output.error);
      const member = this.sessions.get(child);
      const failures = member?.roundFailures;
      if (operation && member && failures)
        operation.onCurrent = () => {
          member.failedTargets = failures;
        };
      return output;
    } finally {
      signal.removeEventListener("abort", abort);
      event({
        finished: true,
        ...(output && { content: output.final_message, block_ids: output.final_message_block_ids }),
      });
    }
  }

  private async createSession(
    params: CreateSessionInput,
    emit: Emit,
    child?: { owner: Conversation; address: string; shared: boolean },
  ) {
    const id = params.id;
    const existing = this.sessions.get(id);
    if (existing?.group?.closed)
      await this.dispatchRequest(IpcMethod.CLOSE_SESSION, { session_id: id }, emit);
    else if (existing) {
      return { id, model: existing.session.model?.id ?? "" };
    }
    if (!/^[a-zA-Z0-9_-]+$/.test(id)) {
      throw new Error("Invalid session ID");
    }
    if (this.opening.has(id)) throw new Error(`Session is already opening: ${id}`);
    this.opening.add(id);
    const privateWorkspace = child?.shared ? undefined : path.join(this.root, "workspaces", id);
    try {
      const role = params.role ?? AgentRole.DEFAULT;
      const classId = params.class_id;
      const userId = params.user_id ?? null;
      const base = child?.owner.config ?? (await this.load());
      const config = params.role_selectors ? { ...base, selectors: params.role_selectors } : base;
      const resolved = this.resolve(config, role, params.selector);
      const extensions = params.extensions ?? {};
      const taskPrompt = [params.prompt ?? "", ...(extensions.prompts ?? [])]
        .filter(Boolean)
        .join("\n\n");
      const compact = this.inspectRole(config, AgentRole.COMPACTION);
      const compactionError =
        "error" in compact
          ? this.roleError(AgentRole.COMPACTION, config.selectors.compaction, compact.error).message
          : undefined;
      const shared = child?.shared ? child.owner.workspace : undefined;
      const cwd = shared?.cwd ?? privateWorkspace;
      if (!cwd) throw new Error("Missing session workspace");
      const workspace = shared ?? new Workspace(cwd);
      if (!shared) {
        await mkdir(cwd, { recursive: true });
        await workspace.initialize(params.files ?? {}, params.readonly ?? []);
      }
      const compactionOverrides = params.compaction ?? {};
      const settings = Settings.isolated({
        modelRoles: config.selectors,
        steeringMode: "all",
        followUpMode: "all",
        "tools.format": "auto",
        "edit.mode": "hashline",
        "autolearn.enabled": false,
        skillful: false,
        includeWorkspaceTree: false,
        "compaction.enabled": true,
        ...compactionOverrides,
        systemPromptTemplates: Object.fromEntries(
          config.allowed.map((model) => [
            `${model.provider}/${model.id}`,
            path.join(import.meta.dir, "prompts", "classroom.md"),
          ]),
        ),
      });
      const reviewOptions = params.meta?.review;
      if (reviewOptions) {
        const files = workspace.entries(true);
        for (const name of [...reviewOptions.targets, ...reviewOptions.sources]) {
          if (!files.has(name)) throw new Error(`Unknown review file: ${name}`);
        }
      }
      const gate = reviewOptions
        ? new ReviewGate(workspace, reviewOptions, () =>
            [...workspace.entries(true).keys()].filter(
              (name) => workspace.resolve(name)?.mutableName,
            ),
          )
        : undefined;
      const self = child?.address ?? "main";
      const limit =
        role === "note_writer" && params.meta?.assistant?.role === "note_assistant"
          ? params.meta.assistant.limit
          : 0;
      const memberId = (address: string) => (address === "main" ? id : `${id}-${address}`);
      const group =
        child?.owner.group ??
        (gate || limit > 0
          ? new SubagentGroup({
              role,
              limit,
              review: gate,
              runChild: (request, signal) => this.runChild(params, request, signal),
              messages: (address) => this.sessions.get(memberId(address))?.session.messages,
              closeChild: async (address) => {
                await this.dispatchRequest(
                  IpcMethod.CLOSE_SESSION,
                  { session_id: memberId(address) },
                  emit,
                );
              },
            })
          : undefined);
      const events: Emit = (name, data) => this.sessions.get(id)?.emit(name, data);
      const flush = child?.shared
        ? child.owner.flush
        : async () => {
            for (const change of await workspace.changes())
              events(RuntimeEvent.FILE, { session_id: id, ...change });
          };
      const sessionHooks: ExtensionFactory = (api) => {
        if (group)
          api.on("context", ({ messages }) => {
            const mail = group.drain(self);
            if (mail.length)
              return {
                messages: [
                  ...messages,
                  ...mail.map((item) => ({
                    role: "user" as const,
                    synthetic: true,
                    content: JSON.stringify(item),
                    timestamp: Date.now(),
                  })),
                ],
              };
          });
        if (extensions.context) {
          api.on("context", async ({ messages }) => {
            if (messages.every((message) => message.role === "user" && message.steering)) return;
            if (!this.callback) throw new Error("Runtime callback handler is unavailable");
            const text = (await this.callback(
              { session_id: id, role, kind: "context", name: "context", arguments: {} },
              this.sessions.get(id)?.run?.controller.signal,
            )) as string;
            if (text) {
              return {
                messages: [
                  { role: "user", synthetic: true, content: text, timestamp: 0 },
                  ...messages,
                ],
              };
            }
          });
        }
        api.on("before_provider_request", (event) =>
          providerView(event.payload, [cwd, this.root, process.cwd()]),
        );
        api.on("session_before_compact", async (event) => {
          if ("error" in compact) {
            console.error(compactionError);
            return { cancel: true };
          }
          const recordCompaction = (attempt: ModelAttempt) =>
            recordModelCall({
              ...attempt,
              operation: "compaction",
              role: AgentRole.COMPACTION,
              classId: classId ?? null,
              userId,
              provider: compact.model.provider,
              requestedModel: compact.model.id,
              priced: hasModelPricing(compact.model),
            });
          return {
            compaction: await compactContext(
              event.preparation,
              await this.requestModel(compact.model, id),
              config.registry.resolver(compact.model, id),
              event.customInstructions,
              event.signal,
              {
                thinkingLevel: compact.thinkingLevel === "auto" ? undefined : compact.thinkingLevel,
                sessionId: id,
                completeImpl: async (model, context, options) => {
                  const started = performance.now();
                  let message: AssistantMessage | undefined;
                  let failure: unknown;
                  try {
                    message = await completeSimple(model, context, options);
                    return message;
                  } catch (error) {
                    failure = error;
                    throw error;
                  } finally {
                    recordCompaction({
                      message,
                      durationMs: performance.now() - started,
                      outcome: modelOutcome(message, options.signal ?? event.signal, failure),
                    });
                  }
                },
                onRemoteUsage: (message) =>
                  recordCompaction({
                    message,
                    durationMs: message.duration ?? 0,
                    outcome: modelOutcome(message, event.signal),
                  }),
              },
            ),
          };
        });
      };
      const customTools = extensionTools(
        extensions.tools ?? [],
        async (name, parameters, signal) => {
          try {
            if (!this.callback) throw new Error("Runtime callback handler is unavailable");
            return (await this.callback(
              {
                session_id: id,
                role,
                kind: "tool",
                name,
                arguments: {
                  parameters,
                  workspace: Object.fromEntries(workspace.entries(true)),
                },
              },
              signal,
            )) as ExtensionToolResult;
          } catch (error) {
            // Scene tools return editable diagnostics as isError. A thrown error stops both roles.
            const owner = child?.owner ?? this.sessions.get(id);
            if (group?.review?.options.sceneId !== undefined && !signal?.aborted && owner?.run) {
              owner.run.abortError ??= error;
              void this.stopRun(owner, owner.run);
            }
            throw error;
          }
        },
      );
      const builtins = new Set<string>(Object.values(WorkspaceTool));
      for (const tool of customTools) {
        if (builtins.has(tool.name)) throw new Error(`Reserved tool name: ${tool.name}`);
      }
      if (group) customTools.push(...group.tools(self));
      const customNames = new Set<string>();
      for (const tool of customTools) {
        if (customNames.has(tool.name)) throw new Error(`Duplicate tool: ${tool.name}`);
        customNames.add(tool.name);
      }
      const toolNames = new Set(params.tools ?? []);
      for (const name of toolNames)
        if (!FILE_TOOLS.has(name) && !customNames.has(name))
          throw new Error(`Unknown tool: ${name}`);
      for (const name of customNames) toolNames.add(name);
      const identity = {
        role,
        userId,
        provider: resolved.model.provider,
        requestedModel: resolved.model.id,
      };
      const chatTimer = new ChatTimer(identity);
      const manager = SessionManager.inMemory(cwd);
      const result = await createAgentSession({
        cwd,
        agentId: id,
        agentName: role,
        agentDir: this.root,
        settings,
        authStorage: this.auth,
        modelRegistry: config.registry,
        telemetry: createSessionTelemetry({
          ...identity,
          sessionId: id,
          classId: classId ?? null,
          onChatStart: () => chatTimer.start(),
          hasPricing: (providerId, modelId) => {
            const model = config.registry.find(providerId, modelId);
            return model ? hasModelPricing(model) : false;
          },
        }),
        model: {
          ...(await this.requestModel(resolved.model, id)),
          ...("model" in compact && {
            compactionModel: `${compact.model.provider}/${compact.model.id}`,
          }),
        },
        thinkingLevel: resolved.thinkingLevel,
        sessionManager: manager,
        toolNames: [...toolNames],
        restrictToolNames: true,
        allowRestrictedCustomTools: true,
        customTools: customTools.map((tool) =>
          Object.assign(tool, { __isToolDefinition: true as const }),
        ),
        preloadedPreparedExtensions: [
          {
            path: "<classroom-session>",
            resolvedPath: "<classroom-session>",
            factory: sessionHooks,
            error: null,
          },
        ],
        skills: [],
        rules: [],
        contextFiles: [],
        promptTemplates: [],
        slashCommands: [],
        noContextFiles: true,
        disableExtensionDiscovery: true,
        enableMCP: false,
        enableLsp: false,
        enableIrc: false,
        skipPythonPreflight: true,
        cacheWarming: "off",
        disableModelFallback: true,
        disableServerSideFallback: true,
        assertDispatchModel: (model) => {
          if (!config.allowed.some((m) => m.provider === model.provider && m.id === model.id))
            throw new Error("Model is outside the project configuration");
        },
      });
      for (const tool of result.session.agent.state.tools) {
        if (customNames.has(tool.name)) continue;
        const execute = tool.execute.bind(tool);
        Object.defineProperty(tool, "openArgStream", { value: undefined, configurable: true });
        if (group && tool.name === WorkspaceTool.READ)
          Object.defineProperty(tool, "description", {
            value:
              tool.description +
              " Read agent://<id> for progress or output. Use ?run=N to select a run and /field/index for JSON. Read history:// for members or history://<id> for turns. Use turns=-1, budget or detail to select history.",
            configurable: true,
          });
        tool.execute = async (callId, args, signal, onUpdate, context) => {
          if (
            group &&
            tool.name === WorkspaceTool.READ &&
            typeof args.path === "string" &&
            /^(agent|history):\/\//.test(args.path)
          ) {
            return { content: [{ type: "text", text: group.read(args.path) }], details: {} };
          }
          const writing = tool.name === WorkspaceTool.WRITE || tool.name === WorkspaceTool.EDIT;
          const invoke = async () => {
            const mode = resolveEditMode({
              settings,
              getActiveModelString: () => resolved.model.id,
            });
            await workspace.check(
              tool.name as WorkspaceTool,
              args,
              mode === "none" ? "replace" : mode,
            );
            let failed = false;
            try {
              const output = await execute(callId, args, signal, onUpdate, context);
              if (tool.name !== WorkspaceTool.WRITE || output.isError) return output;
              const details = output.details;
              const diagnostics =
                details && typeof details === "object" && "diagnostics" in details
                  ? details.diagnostics
                  : undefined;
              output.content = diagnostics
                ? [{ type: "text", text: JSON.stringify(diagnostics) }]
                : [];
              return output;
            } catch (error) {
              failed = true;
              throw error;
            } finally {
              if (writing) {
                try {
                  await flush();
                } catch (error) {
                  // biome-ignore lint/correctness/noUnsafeFinally: Propagate change errors only when execute succeeded, preserving its original failure.
                  if (!failed) throw error;
                }
              }
            }
          };
          return writing ? workspace.exclusive(invoke) : invoke();
        };
      }
      this.sessions.set(id, {
        session: result.session,
        chatTimer,
        owner: child?.owner,
        config,
        role,
        compactionError,
        workspace,
        emit,
        group,
        self,
        flush,
        taskPrompt,
        extensions,
        reviewTargets: params.meta?.review_targets,
        reviewSceneId: params.meta?.review_scene_id,
        changedTargets: params.meta?.changed_targets ?? [],
        failedTargets: new Set(),
      });
      return { id, model: result.session.model?.id ?? "" };
    } catch (error) {
      if (privateWorkspace) await rm(privateWorkspace, { recursive: true, force: true });
      throw error;
    } finally {
      this.opening.delete(id);
    }
  }

  async close() {
    for (const controller of this.generations.values()) controller.abort();
    await Promise.all(
      [...this.sessions.keys()]
        .filter((id) => this.sessions.get(id)?.self === "main")
        .map((id) => this.dispatchRequest(IpcMethod.CLOSE_SESSION, { session_id: id }, () => {})),
    );
    this.auth?.close();
    await flushTelemetry();
  }
}
