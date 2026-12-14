<script setup lang="ts">
import {
  Code,
  Database,
  KeyRound,
  LayoutDashboard,
  LogIn,
  Plus,
  RefreshCw,
  Save,
  Server,
  Trash2,
  Users,
  X,
} from "@lucide/vue";
import {
  computed,
  inject,
  onActivated,
  onDeactivated,
  onMounted,
  onUnmounted,
  reactive,
  readonly,
  ref,
  shallowRef,
  watch,
} from "vue";
import { requestJson } from "../../api/client";
import type {
  JsonObject,
  JsonSchema,
  JsonValue,
  LlmCatalogResponse,
  LlmConfigurationRequest,
  LlmModelsDefinition,
  LlmProviderDefinition,
  ModelDef,
} from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import SchemaForm from "../../components/SchemaForm.vue";
import { resolveSchema } from "../../components/schemaForm";
import { viewActiveKey } from "../../core/viewUpdates";
import { appStore } from "../../stores/app";

const props = defineProps<{
  system?: boolean;
  usePersonal?: boolean;
  personalDisabled?: boolean;
}>();
const emit = defineEmits<{ setPersonal: [enabled: boolean] }>();
type ProviderConnection = Omit<LlmProviderDefinition, "models" | "modelOverrides">;
type ModelExtensions = Omit<LlmModelsDefinition, "providers">;

const tabs = [
  { id: "overview", label: "概览", icon: LayoutDashboard },
  { id: "providers", label: "提供方", icon: Server },
  { id: "models", label: "模型", icon: Database },
  { id: "roles", label: "角色", icon: Users },
  { id: "raw", label: "原始配置", icon: Code },
];
const tab = ref("overview");
const catalog = shallowRef<LlmCatalogResponse>({
  providers: [],
  role_definitions: [],
  selectors: {},
  roles: {},
  role_errors: {},
  definitions: { models: { providers: {} }, roles: {} },
  definition_schema: {},
  login: null,
  login_status: "",
});
const draft = ref<LlmConfigurationRequest>({ models: { providers: {} }, roles: {} });
const ready = ref(false);
const busy = ref(false);
const error = ref("");
const message = ref("");
const modelProvider = ref("");
const preset = ref("custom");
const newProviderId = ref("");
const newProvider = ref<LlmProviderDefinition>({
  baseUrl: "",
  api: "openai-completions",
  auth: "apiKey",
  models: [],
});
const credentialKeys = reactive<Record<string, string>>({});
const discovered = reactive<Record<string, ModelDef[]>>({});
const newModels = reactive<Record<string, ModelDef>>({});
const roleDrafts = reactive<Record<string, { target: string; level: string }>>({});
const rawModels = ref("");
const rawRoles = ref("");
const rawChanged = ref(false);
const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "auto", "max"];
const levelOptions = [
  { value: "", label: "不指定" },
  ...levels.map((value) => ({ value, label: value })),
];
const labels: Record<string, string> = {
  baseUrl: "端点地址",
  apiKey: "API Key",
  api: "协议",
  auth: "鉴权方式",
  headers: "请求头",
  compat: "协议兼容",
  remoteCompaction: "服务端上下文压缩",
  discovery: "端点模型发现",
  models: "模型",
  modelOverrides: "模型覆盖",
  id: "模型 ID",
  name: "显示名称",
  kind: "模型用途",
  reasoning: "支持思考",
  thinking: "思考控制",
  input: "输入类型",
  contextWindow: "上下文窗口",
  maxContextWindow: "最大上下文窗口",
  maxTokens: "输出 token 上限",
  cost: "模型价格",
  promptCache: "提示词缓存",
  tokenizer: "分词器",
  supportsTools: "支持工具调用",
  extraBody: "额外请求参数",
  whenThinking: "思考模式兼容设置",
  mode: "控制模式",
  efforts: "支持的思考级别",
  defaultLevel: "默认思考级别",
  effortMap: "思考级别映射",
  authHeader: "发送鉴权头",
  requestMetadata: "请求元数据",
  transport: "传输方式",
  contextPromotionTarget: "扩展上下文目标",
  compactionModel: "压缩模型",
  providers: "提供方",
  output: "输出类型",
  cacheRead: "缓存读取",
  cacheWrite: "缓存写入",
};
const priceLabels: Record<string, string> = {
  input: "输入价格",
  output: "输出价格",
  cacheRead: "缓存读取价格",
  cacheWrite: "缓存写入价格",
};
const canRead = computed(() => appStore.can(props.system ? "admin.llm.read" : "llm.catalog.read"));
const canConfigure = computed(() =>
  appStore.can(props.system ? "admin.llm.write" : "llm.configuration.write"),
);
const canEditKey = computed(() =>
  props.system ? canConfigure.value : appStore.can("llm.credentials.write"),
);
const path = props.system ? "/api/admin/platform-llm" : "/api/llm/configuration";
const providerId = ref("");
function applySystem(value: LlmCatalogResponse & { api_key: string }) {
  const id = value.providers[0]?.id;
  if (!id) throw new Error("系统设置缺少模型提供方．");
  providerId.value = id;
  credentialKeys[id] = value.api_key;
  ready.value = false;
  apply(value);
}
function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}
function labelSchema(schema: JsonSchema, price = false, ancestors = new Set<string>()): JsonSchema {
  if (schema.$ref && ancestors.has(schema.$ref)) return schema;
  const next = schema.$ref ? new Set([...ancestors, schema.$ref]) : ancestors;
  const value = resolveSchema(schema, catalog.value.definition_schema);
  return {
    ...value,
    ...(value.properties
      ? {
          properties: Object.fromEntries(
            Object.entries(value.properties).map(([key, child]) => [
              key,
              {
                ...labelSchema(child, key === "cost", next),
                title:
                  price && priceLabels[key]
                    ? `${priceLabels[key]}（美元/百万词元）`
                    : (labels[key] ?? child.title ?? key),
              },
            ]),
          ),
        }
      : {}),
    ...(value.items ? { items: labelSchema(value.items, false, next) } : {}),
    ...(typeof value.additionalProperties === "object"
      ? { additionalProperties: labelSchema(value.additionalProperties, false, next) }
      : {}),
    ...(value.anyOf ? { anyOf: value.anyOf.map((item) => labelSchema(item, price, next)) } : {}),
    ...(value.oneOf ? { oneOf: value.oneOf.map((item) => labelSchema(item, price, next)) } : {}),
  };
}
const providerSchema = computed(() => {
  const providers = resolveSchema(
    catalog.value.definition_schema.properties?.providers ?? {},
    catalog.value.definition_schema,
  );
  return labelSchema(
    typeof providers.additionalProperties === "object" ? providers.additionalProperties : {},
  );
});
const connectionSchema = computed(() => ({
  ...providerSchema.value,
  properties: Object.fromEntries(
    Object.entries(providerSchema.value.properties ?? {}).filter(([key]) =>
      props.system
        ? ["baseUrl", "api"].includes(key)
        : key !== "models" && key !== "modelOverrides",
    ),
  ),
  required: providerSchema.value.required?.filter(
    (key) => key !== "models" && key !== "modelOverrides",
  ),
  additionalProperties: false,
}));
const modelSchema = computed(() =>
  labelSchema(
    resolveSchema(providerSchema.value.properties?.models ?? {}, catalog.value.definition_schema)
      .items ?? {},
  ),
);
const overrideSchema = computed(() =>
  labelSchema(
    providerSchema.value.properties?.modelOverrides ?? { type: "object", additionalProperties: {} },
  ),
);
const extensionsSchema = computed(() => {
  const schema = labelSchema(catalog.value.definition_schema);
  const { providers: _providers, ...properties } = schema.properties ?? {};
  return {
    ...schema,
    properties,
    required: catalog.value.definition_schema.required?.filter((key) => key !== "providers"),
  };
});
const providerIds = computed(() => Object.keys(draft.value.models.providers).sort());
const providerOptions = computed(() => providerIds.value.map((value) => ({ value, label: value })));
const selectedProvider = computed(() => draft.value.models.providers[modelProvider.value]);
const modelCount = computed(() =>
  catalog.value.providers.reduce((count, provider) => count + provider.models.length, 0),
);
const missingCredentials = computed(() =>
  catalog.value.providers.filter((provider) => provider.auth !== "none" && !provider.configured),
);
const modelOptions = computed(() =>
  providerIds.value.flatMap((provider) =>
    (draft.value.models.providers[provider]?.models ?? []).map((model) => ({
      value: `${provider}/${model.id}`,
      label: `${provider} / ${model.name || model.id}`,
    })),
  ),
);
const roleOptions = computed(() =>
  catalog.value.role_definitions.map((role) => ({
    value: `@${role.id}`,
    label: `${role.title}（@${role.id}）`,
  })),
);
const missingModels = computed(() => {
  const known = new Set(selectedProvider.value?.models.map((model) => model.id) ?? []);
  return (discovered[modelProvider.value] ?? []).filter((model) => !known.has(model.id));
});
const visible = inject(viewActiveKey, readonly(ref(true)));
const selected = ref(true);
onActivated(() => {
  selected.value = true;
});
onDeactivated(() => {
  selected.value = false;
});
const active = computed(() => visible.value && selected.value);
let loginTimer: ReturnType<typeof setInterval> | undefined;
let disposed = false;
function syncLoginTimer(): void {
  if (loginTimer) clearInterval(loginTimer);
  loginTimer = undefined;
  if (disposed) return;
  if (
    active.value &&
    appStore.can("admin.panel.open") &&
    appStore.can("llm.opencode.manage") &&
    catalog.value.login
  )
    loginTimer = setInterval(() => {
      if (!busy.value) void run(load);
    }, 2000);
}
watch(active, (visible) => {
  syncLoginTimer();
  if (
    visible &&
    appStore.can("admin.panel.open") &&
    appStore.can("llm.opencode.manage") &&
    catalog.value.login
  )
    void run(load);
});
watch(providerIds, (ids) => {
  if (!ids.includes(modelProvider.value)) modelProvider.value = ids[0] ?? "";
  for (const id of ids) if (!newModels[id]) newModels[id] = { id: "" };
});
function splitSelector(selector: string): { target: string; level: string } {
  if (!selector.includes(",")) {
    const index = selector.lastIndexOf(":");
    if (index !== -1 && levels.includes(selector.slice(index + 1)))
      return { target: selector.slice(0, index), level: selector.slice(index + 1) };
  }
  return { target: selector, level: "" };
}
function syncRoleDrafts(): void {
  for (const role of catalog.value.role_definitions)
    roleDrafts[role.id] = splitSelector(
      draft.value.roles[role.id] ?? catalog.value.selectors[role.id] ?? "",
    );
}
function apply(value: LlmCatalogResponse): void {
  catalog.value = value;
  if (!ready.value) {
    draft.value = clone(value.definitions);
    syncRoleDrafts();
    syncRaw();
    ready.value = true;
  }
  syncLoginTimer();
}
async function load(): Promise<void> {
  if (!canRead.value) return;
  if (props.system) applySystem(await requestJson("GET", path));
  else apply(await requestJson<LlmCatalogResponse>("GET", "/api/llm/catalog"));
}
async function run(action: () => Promise<void>): Promise<void> {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  message.value = "";
  try {
    await action();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function persist(): Promise<void> {
  if (!canConfigure.value) return;
  if (props.system) {
    const id = providerIds.value[0];
    if (!id) return;
    applySystem(
      await requestJson("PUT", path, {
        ...draft.value,
        provider_id: providerId.value,
        api_key: credentialKeys[id],
      }),
    );
  } else apply(await requestJson<LlmCatalogResponse>("PUT", path, draft.value));
  if (!rawChanged.value) syncRaw();
  message.value = "已保存配置．";
}
function saveConfiguration(): void {
  void run(persist);
}
function providerConnection(id: string): ProviderConnection {
  const {
    models: _models,
    modelOverrides: _overrides,
    ...connection
  } = draft.value.models.providers[id] ?? { models: [] };
  return connection;
}
function setConnection(id: string, value: ProviderConnection): void {
  const previous = draft.value.models.providers[id];
  if (!previous) return;
  draft.value.models.providers[id] = {
    ...value,
    ...(props.system ? { auth: "apiKey" as const } : {}),
    models: previous.models,
    ...(previous.modelOverrides === undefined ? {} : { modelOverrides: previous.modelOverrides }),
  };
}
function setPreset(value: string): void {
  preset.value = value;
  newProvider.value = {
    ...newProvider.value,
    baseUrl: value === "opencode-go" ? "https://opencode.ai/inference/go/openai/v1" : "",
    api: "openai-completions",
    auth: value === "opencode-go" ? "oauth" : "apiKey",
  };
  if (!newProviderId.value || newProviderId.value === "opencode-go")
    newProviderId.value = value === "opencode-go" ? "opencode-go" : "";
}
async function createProvider(): Promise<void> {
  if (!canConfigure.value) return;
  const id = newProviderId.value.trim();
  if (id in draft.value.models.providers) throw new Error("提供方标识已存在．");
  const { models, ...connection } = newProvider.value;
  const value = await requestJson<LlmCatalogResponse>("POST", "/api/llm/providers", {
    id,
    ...connection,
    ...(models.length ? { models } : {}),
  });
  const definition = value.definitions.models.providers[id];
  if (definition) draft.value.models.providers[id] = clone(definition);
  apply(value);
  modelProvider.value = id;
  newProviderId.value = "";
  newProvider.value = { baseUrl: "", api: "openai-completions", auth: "apiKey", models: [] };
  preset.value = "custom";
  if (!rawChanged.value) syncRaw();
  message.value = "已添加提供方．";
}
async function deleteProvider(id: string): Promise<void> {
  if (!canConfigure.value) return;
  const providers = { ...draft.value.models.providers };
  delete providers[id];
  const next = { models: { ...draft.value.models, providers }, roles: draft.value.roles };
  const value = await requestJson<LlmCatalogResponse>("PUT", "/api/llm/configuration", next);
  draft.value = next;
  apply(value);
  if (!rawChanged.value) syncRaw();
  message.value = "已删除提供方．";
}
async function saveCredentials(id: string): Promise<void> {
  if (!appStore.can("llm.credentials.write")) return;
  await requestJson("POST", "/api/llm/credentials", { provider: id, api_key: credentialKeys[id] });
  credentialKeys[id] = "";
  await load();
  message.value = "已保存凭据．";
}
async function deleteCredentials(id: string): Promise<void> {
  if (!appStore.can("llm.credentials.write")) return;
  await requestJson("DELETE", `/api/llm/credentials/${encodeURIComponent(id)}`);
  await load();
  message.value = "已删除凭据．";
}
async function login(provider: string, force = false): Promise<void> {
  if (!appStore.can("admin.panel.open") || !appStore.can("llm.opencode.manage")) return;
  await requestJson("POST", "/api/llm/opencode/login", { provider, force });
  await load();
}
async function cancelLogin(): Promise<void> {
  if (!appStore.can("admin.panel.open") || !appStore.can("llm.opencode.manage")) return;
  await requestJson("DELETE", "/api/llm/opencode/login");
  await load();
}
async function discover(): Promise<void> {
  if (!canConfigure.value) return;
  const id = modelProvider.value;
  const result = await requestJson<{ models: ModelDef[] }>("POST", "/api/llm/discover", {
    provider: id,
  });
  discovered[id] = result.models;
}
async function addDiscovered(models: ModelDef[]): Promise<void> {
  const provider = selectedProvider.value;
  if (!provider) return;
  const known = new Set(provider.models.map((model) => model.id));
  provider.models.push(
    ...models.filter((model) => !known.has(model.id)).map((model) => clone(model)),
  );
  await persist();
}
async function addModel(id: string): Promise<void> {
  const model = newModels[id];
  const provider = draft.value.models.providers[id];
  if (!model || !provider) return;
  if (provider.models.some((item) => item.id === model.id)) throw new Error("模型 ID 已存在．");
  provider.models.push(clone(model));
  await persist();
  newModels[id] = { id: "" };
}
async function deleteModel(id: string, index: number): Promise<void> {
  const provider = draft.value.models.providers[id];
  if (!provider) return;
  provider.models.splice(index, 1);
  await persist();
}
function rolesUsing(provider: string, model: string): string[] {
  return Object.entries(catalog.value.roles)
    .filter(([, value]) => value.provider === provider && value.model === model)
    .map(([role]) => role)
    .sort();
}
function updateRole(id: string, field: "target" | "level", value: string): void {
  const draftRole = roleDrafts[id];
  if (!draftRole) return;
  draftRole[field] = value;
  draft.value.roles[id] = draftRole.level
    ? `${draftRole.target.trim()}:${draftRole.level}`
    : draftRole.target.trim();
}
function appendCandidate(id: string, value: string): void {
  if (!value) return;
  const target = roleDrafts[id]?.target.trim() ?? "";
  updateRole(id, "target", target ? `${target},${value}` : value);
}
function resolvedRole(id: string): string {
  const role = catalog.value.roles[id];
  return role
    ? `${role.provider}/${role.model}${role.thinkingLevel ? `:${role.thinkingLevel}` : ""}`
    : "—";
}
function syncRaw(): void {
  rawModels.value = JSON.stringify(draft.value.models, null, 2);
  rawRoles.value = JSON.stringify(draft.value.roles, null, 2);
  rawChanged.value = false;
}
function parseObject(value: string): JsonObject {
  const result = JSON.parse(value) as JsonValue;
  if (typeof result !== "object" || result === null || Array.isArray(result))
    throw new Error("原始配置必须是 JSON 对象．");
  return result;
}
async function saveRaw(): Promise<void> {
  if (!canConfigure.value) return;
  const next = { models: parseObject(rawModels.value), roles: parseObject(rawRoles.value) };
  if (props.system) {
    applySystem(
      await requestJson("PUT", path, {
        ...next,
        provider_id: Object.keys(next.models.providers ?? {})[0],
      }),
    );
    message.value = "已保存配置．";
    return;
  }
  const value = await requestJson<LlmCatalogResponse>("PUT", path, next);
  draft.value = clone(value.definitions);
  apply(value);
  syncRoleDrafts();
  syncRaw();
  message.value = "已保存配置．";
}
function extensions(): ModelExtensions {
  const { providers: _providers, ...extensions } = draft.value.models;
  return extensions;
}
function setExtensions(value: ModelExtensions): void {
  draft.value.models = {
    ...value,
    providers: draft.value.models.providers,
  };
}
function restartLogin(): void {
  const loginState = catalog.value.login;
  if (loginState) void run(() => login(loginState.provider, true));
}
function setModel(provider: string, index: number, value: ModelDef): void {
  const definition = draft.value.models.providers[provider];
  if (definition) definition.models[index] = value;
}
function setOverrides(provider: string, value: LlmProviderDefinition["modelOverrides"]): void {
  const definition = draft.value.models.providers[provider];
  if (!definition) return;
  if (value === undefined) delete definition.modelOverrides;
  else definition.modelOverrides = value;
}
onMounted(() => {
  void run(load);
});
onUnmounted(() => {
  disposed = true;
  if (loginTimer) clearInterval(loginTimer);
});
</script>

<template>
  <section v-if="canRead" class="llm-settings" data-llm-settings>
    <header class="section-heading">
      <h2>LLM</h2>
      <AppButton
        :icon="RefreshCw"
        icon-only
        aria-label="刷新配置"
        title="刷新配置"
        :disabled="busy"
        data-llm-action="refresh"
        @click="run(load)"
      />
    </header>
    <AppFormField v-if="!system" id="llm-use-personal" label="使用个人 LLM 配置" checkbox>
      <input
        id="llm-use-personal"
        type="checkbox"
        :checked="usePersonal"
        :disabled="personalDisabled || busy || !canConfigure"
        @click.prevent="emit('setPersonal', !usePersonal)"
      >
    </AppFormField>
    <div class="settings-tabs" role="tablist" aria-label="LLM 设置">
      <AppButton
        v-for="item in tabs"
        :id="`llm-tab-${item.id}`"
        :key="item.id"
        :icon="item.icon"
        :variant="tab === item.id ? 'primary' : 'text'"
        role="tab"
        :aria-selected="tab === item.id"
        :aria-controls="`llm-panel-${item.id}`"
        :data-llm-tab="item.id"
        @click="tab = item.id"
        >{{
          item.label
        }}</AppButton
      >
    </div>
    <p v-if="error" role="alert" data-llm-error>{{ error }}</p>
    <p v-if="message" role="status" data-llm-status>{{ message }}</p>
    <template v-if="ready">
      <div
        v-show="tab === 'overview'"
        id="llm-panel-overview"
        role="tabpanel"
        aria-labelledby="llm-tab-overview"
        class="tab-content"
      >
        <AppPanel title="配置摘要"
          ><dl class="summary">
            <dt>提供方</dt>
            <dd>{{ catalog.providers.length }}</dd>
            <dt>模型</dt>
            <dd>{{ modelCount }}</dd>
            <dt>角色</dt>
            <dd>{{ catalog.role_definitions.length }}</dd>
            <dt>凭据</dt>
            <dd>
              {{
                missingCredentials.length
                  ? `缺少：${missingCredentials.map((provider) => provider.id).join("、")}`
                  : "全部已配置"
              }}
            </dd>
          </dl>
          <p v-if="!catalog.providers.length">尚无提供方．在「提供方」页接入端点．</p>
          <p v-for="provider in missingCredentials" :key="provider.id" class="warning">
            {{
              `${provider.id} 未配置凭据．${provider.auth === "oauth" ? "在「提供方」页关联套餐．" : "在「提供方」页填写 API Key．"}`
            }}
          </p>
        </AppPanel>
        <AppPanel title="角色分配"
          ><dl class="assignments">
            <template v-for="role in catalog.role_definitions" :key="role.id"
              ><dt>{{ role.title }} <small>{{ role.id }}</small></dt>
              <dd>
                <code>{{ catalog.selectors[role.id] }}</code
                ><span> → {{ resolvedRole(role.id) }}</span>
                <p v-if="catalog.role_errors[role.id]" class="warning">
                  {{ catalog.role_errors[role.id]?.error }}
                </p>
              </dd></template
            >
          </dl></AppPanel
        >
      </div>

      <div
        v-show="tab === 'providers'"
        id="llm-panel-providers"
        role="tabpanel"
        aria-labelledby="llm-tab-providers"
        class="tab-content"
      >
        <AppPanel
          v-if="
            appStore.can('admin.panel.open') &&
            !system &&
            appStore.can('llm.opencode.manage') &&
            catalog.login
          "
          title="等待 OpenCode 授权"
          data-llm-login
        >
          <a :href="catalog.login.uri" target="_blank" rel="noopener noreferrer">打开授权页面</a>
          <p>授权码：<strong data-llm-login-code>{{ catalog.login.code }}</strong></p>
          <p>{{ `有效期：${Math.max(1, Math.ceil(catalog.login.valid_for / 60))} 分钟` }}</p>
          <p>{{ catalog.login_status }}</p>
          <div class="actions">
            <AppButton
              :icon="LogIn"
              :disabled="busy"
              data-llm-action="restart-login"
              @click="restartLogin"
              >重新授权</AppButton
            ><AppButton
              :icon="X"
              :disabled="busy"
              data-llm-action="cancel-login"
              @click="run(cancelLogin)"
              >取消授权</AppButton
            >
          </div>
        </AppPanel>
        <p v-else-if="catalog.login_status" role="status">{{ catalog.login_status }}</p>
        <AppPanel v-for="id in providerIds" :key="id" :title="id" :data-llm-provider="id">
          <p class="provider-status">
            {{
              `${draft.models.providers[id]?.models.length ?? 0} 个模型，${catalog.providers.find((provider) => provider.id === id)?.configured ? "凭据已配置" : draft.models.providers[id]?.auth === "none" ? "无需鉴权" : "凭据未配置"}`
            }}
          </p>
          <details>
            <summary>连接与凭据</summary>
            <form @submit.prevent="saveConfiguration">
              <template v-if="system">
                <AppFormField id="platform-provider" label="提供方 ID"
                  ><input
                    id="platform-provider"
                    v-model.trim="providerId"
                    required
                    :disabled="!canConfigure || busy"
                  ></AppFormField
                >
                <AppFormField id="platform-key" label="API Key"
                  ><input
                    id="platform-key"
                    v-model="credentialKeys[id]"
                    :disabled="!canConfigure || busy"
                    spellcheck="false"
                  ></AppFormField
                >
              </template>
              <SchemaForm
                :schema="connectionSchema"
                :root-schema="catalog.definition_schema"
                :model-value="providerConnection(id)"
                :disabled="!canConfigure || busy"
                :path="`provider.${id}`"
                @update:model-value="setConnection(id, $event)"
              /><AppButton
                :icon="Save"
                variant="primary"
                type="submit"
                :disabled="!canConfigure || busy"
                data-llm-action="save-provider"
                >保存提供方</AppButton
              >
            </form>
          </details>
          <form
            v-if="
              !system &&
              canEditKey &&
              draft.models.providers[id]?.auth !== 'none' &&
              draft.models.providers[id]?.auth !== 'oauth'
            "
            @submit.prevent="run(() => saveCredentials(id))"
          >
            <AppFormField :id="`llm-key-${id}`" label="API Key"
              ><input
                :id="`llm-key-${id}`"
                v-model="credentialKeys[id]"
                type="password"
                autocomplete="off"
                data-llm-credential
              ></AppFormField
            ><AppButton
              :icon="KeyRound"
              type="submit"
              :disabled="busy || !credentialKeys[id]?.trim()"
              data-llm-action="save-credential"
              >保存凭据</AppButton
            >
          </form>
          <div class="actions">
            <AppButton
              v-if="
                appStore.can('admin.panel.open') &&
                !system &&
                appStore.can('llm.opencode.manage') &&
                draft.models.providers[id]?.auth === 'oauth'
              "
              :icon="LogIn"
              :disabled="busy"
              data-llm-action="login"
              @click="run(() => login(id))"
              >关联套餐</AppButton
            ><AppButton
              v-if="
                !system &&
                canEditKey &&
                catalog.providers.find((provider) => provider.id === id)?.configured &&
                draft.models.providers[id]?.auth !== 'none'
              "
              :icon="KeyRound"
              variant="danger"
              :disabled="busy"
              data-llm-action="delete-credential"
              @click="run(() => deleteCredentials(id))"
              >删除凭据</AppButton
            ><AppButton
              v-if="!system && canConfigure"
              :icon="Trash2"
              variant="danger"
              :disabled="busy"
              data-llm-action="delete-provider"
              @click="run(() => deleteProvider(id))"
              >删除提供方</AppButton
            >
          </div>
        </AppPanel>
        <AppPanel v-if="!system && canConfigure" title="添加提供方" data-llm-new-provider
          ><form @submit.prevent="run(createProvider)">
            <AppFormField id="llm-preset" label="预设"
              ><AppSelect
                id="llm-preset"
                :model-value="preset"
                :options="[
                  { value: 'custom', label: 'OpenAI 兼容端点' },
                  { value: 'opencode-go', label: 'OpenCode Go' },
                ]"
                :disabled="!canConfigure || busy"
                data-llm-preset
                @update:model-value="setPreset"
              /></AppFormField
            >
            <AppFormField id="llm-provider-id" label="提供方标识"
              ><input
                id="llm-provider-id"
                v-model="newProviderId"
                required
                :disabled="!canConfigure || busy"
                data-llm-provider-id
              ></AppFormField
            >
            <SchemaForm
              :schema="providerSchema"
              :root-schema="catalog.definition_schema"
              :model-value="newProvider"
              :disabled="!canConfigure || busy"
              path="new-provider"
              @update:model-value="newProvider = $event"
            />
            <AppButton
              :icon="Plus"
              variant="primary"
              type="submit"
              :disabled="!canConfigure || busy"
              data-llm-action="create-provider"
              >添加提供方</AppButton
            >
          </form></AppPanel
        >
        <AppPanel v-if="!system" title="配置扩展参数"
          ><form @submit.prevent="saveConfiguration">
            <SchemaForm
              :schema="extensionsSchema"
              :root-schema="catalog.definition_schema"
              :model-value="extensions()"
              :disabled="!canConfigure || busy"
              path="extensions"
              @update:model-value="setExtensions"
            /><AppButton
              :icon="Save"
              type="submit"
              :disabled="!canConfigure || busy"
              data-llm-action="save-extensions"
              >保存扩展参数</AppButton
            >
          </form></AppPanel
        >
      </div>

      <div
        v-show="tab === 'models'"
        id="llm-panel-models"
        role="tabpanel"
        aria-labelledby="llm-tab-models"
        class="tab-content"
      >
        <AppFormField v-if="providerIds.length" id="llm-model-provider" label="模型提供方"
          ><AppSelect
            id="llm-model-provider"
            v-model="modelProvider"
            :options="providerOptions"
            data-llm-model-provider
          /></AppFormField
        >
        <p v-else>尚无模型．在「提供方」页接入端点．</p>
        <template v-for="id in providerIds" :key="id">
          <div v-show="modelProvider === id" class="provider-models" :data-llm-models-provider="id">
            <AppPanel :title="`${id} 的已配置模型`">
              <p v-if="!draft.models.providers[id]?.models.length">
                尚无模型．检查端点模型后可添加模型．
              </p>
              <details
                v-for="(model, index) in draft.models.providers[id]?.models ?? []"
                :key="index"
                class="model-details"
                :data-llm-model="model.id"
              >
                <summary>
                  {{ model.name || model.id }}
                  <small>{{ model.contextWindow ?? "—" }} / {{ model.maxTokens ?? "—" }}</small>
                </summary>
                <dl class="model-summary">
                  <dt>模型 ID</dt>
                  <dd>{{ model.id }}</dd>
                  <dt>输入类型</dt>
                  <dd>{{ model.input?.join(" / ") || "—" }}</dd>
                  <dt>支持思考</dt>
                  <dd>{{ model.reasoning ? "是" : "否" }}</dd>
                  <template v-for="(label, key) in priceLabels" :key="key"
                    ><dt>{{ label }}（美元/百万词元）</dt>
                    <dd>
                      {{ model.cost?.[key as keyof NonNullable<ModelDef["cost"]>] ?? "未知" }}
                    </dd></template
                  >
                  <dt>使用角色</dt>
                  <dd>{{ rolesUsing(id, model.id).join("、") || "—" }}</dd>
                </dl>
                <form @submit.prevent="saveConfiguration">
                  <SchemaForm
                    :schema="modelSchema"
                    :root-schema="catalog.definition_schema"
                    :model-value="model"
                    :disabled="!canConfigure || busy"
                    :path="`model.${id}.${index}`"
                    @update:model-value="setModel(id, index, $event)"
                  />
                  <div class="actions">
                    <AppButton
                      :icon="Save"
                      variant="primary"
                      type="submit"
                      :disabled="!canConfigure || busy"
                      data-llm-action="save-model"
                      >保存模型</AppButton
                    ><AppButton
                      :icon="Trash2"
                      variant="danger"
                      :disabled="
                        !canConfigure ||
                        busy ||
                        !!rolesUsing(id, model.id).length ||
                        (draft.models.providers[id]?.models.length ?? 0) <= 1
                      "
                      data-llm-action="delete-model"
                      @click="run(() => deleteModel(id, index))"
                      >删除模型</AppButton
                    >
                  </div>
                </form>
              </details>
            </AppPanel>
            <AppPanel title="添加模型"
              ><form @submit.prevent="run(() => addModel(id))">
                <SchemaForm
                  :schema="modelSchema"
                  :root-schema="catalog.definition_schema"
                  :model-value="newModels[id]"
                  :disabled="!canConfigure || busy"
                  :path="`new-model.${id}`"
                  @update:model-value="$event && (newModels[id] = $event)"
                /><AppButton
                  :icon="Plus"
                  variant="primary"
                  type="submit"
                  :disabled="!canConfigure || busy"
                  data-llm-action="add-model"
                  >添加模型</AppButton
                >
              </form></AppPanel
            >
            <AppPanel v-if="!system" title="模型覆盖"
              ><form @submit.prevent="saveConfiguration">
                <SchemaForm
                  :schema="overrideSchema"
                  :root-schema="catalog.definition_schema"
                  :model-value="draft.models.providers[id]?.modelOverrides"
                  :required="false"
                  label="模型覆盖"
                  :disabled="!canConfigure || busy"
                  :path="`overrides.${id}`"
                  @update:model-value="setOverrides(id, $event)"
                /><AppButton
                  :icon="Save"
                  type="submit"
                  :disabled="!canConfigure || busy"
                  data-llm-action="save-overrides"
                  >保存模型覆盖</AppButton
                >
              </form></AppPanel
            >
          </div>
        </template>
        <AppPanel v-if="!system && canConfigure && selectedProvider" title="发现端点模型"
          ><AppButton
            :icon="RefreshCw"
            :disabled="!canConfigure || busy"
            data-llm-action="discover"
            @click="run(discover)"
            >检查端点模型</AppButton
          >
          <p v-if="!discovered[modelProvider]">尚未检查端点模型．</p>
          <template v-else
            ><p>
              {{
                `端点返回 ${discovered[modelProvider]?.length ?? 0} 个模型，${missingModels.length} 个尚未添加．`
              }}
            </p>
            <ul class="discovered-models">
              <li
                v-for="model in missingModels"
                :key="model.id"
                :data-llm-discovered-model="model.id"
              >
                <span
                  ><strong>{{ model.id }}</strong><small v-if="model.name">{{ model.name }}</small
                  ><small
                    >上下文：{{ model.contextWindow ?? "—" }} tokens，输入：{{
                      model.input?.join(" / ") || "—"
                    }}</small
                  ></span
                ><AppButton
                  :icon="Plus"
                  :disabled="!canConfigure || busy"
                  data-llm-action="add-discovered"
                  @click="run(() => addDiscovered([model]))"
                  >添加模型</AppButton
                >
              </li>
            </ul>
            <AppButton
              v-if="missingModels.length"
              :icon="Plus"
              variant="primary"
              :disabled="!canConfigure || busy"
              data-llm-action="add-all-discovered"
              @click="run(() => addDiscovered(missingModels))"
              >添加全部（{{ missingModels.length }}）</AppButton
            ></template
          ></AppPanel
        >
      </div>

      <div
        v-show="tab === 'roles'"
        id="llm-panel-roles"
        role="tabpanel"
        aria-labelledby="llm-tab-roles"
        class="tab-content"
      >
        <AppPanel
          v-for="role in catalog.role_definitions"
          :key="role.id"
          :title="`${role.title}（${role.id}）`"
          :data-llm-role="role.id"
          ><form v-if="roleDrafts[role.id]" @submit.prevent="saveConfiguration">
            <AppFormField :id="`llm-role-${role.id}`" label="模型或角色引用"
              ><input
                :id="`llm-role-${role.id}`"
                :value="roleDrafts[role.id]?.target"
                list="llm-role-candidates"
                required
                :disabled="!canConfigure || busy"
                placeholder="provider/model,@role"
                data-llm-role-target
                @input="updateRole(role.id, 'target', ($event.target as HTMLInputElement).value)"
              ></AppFormField
            >
            <AppFormField :id="`llm-role-candidate-${role.id}`" label="候选模型或角色"
              ><AppSelect
                :id="`llm-role-candidate-${role.id}`"
                model-value=""
                :options="[
                  { value: '', label: '添加候选' },
                  ...modelOptions,
                  ...roleOptions.filter((option) => option.value !== `@${role.id}`),
                ]"
                :disabled="!canConfigure || busy"
                data-llm-role-candidate
                @update:model-value="appendCandidate(role.id, $event)"
              /></AppFormField
            >
            <AppFormField :id="`llm-level-${role.id}`" label="思考级别"
              ><AppSelect
                :id="`llm-level-${role.id}`"
                :model-value="roleDrafts[role.id]?.level ?? ''"
                :options="levelOptions"
                :disabled="!canConfigure || busy"
                data-llm-role-level
                @update:model-value="updateRole(role.id, 'level', $event)"
              /></AppFormField
            >
            <p v-if="role.default_selector">默认引用：<code>{{ role.default_selector }}</code></p>
            <p>生效模型：<code data-llm-resolved-model>{{ resolvedRole(role.id) }}</code></p>
            <p
              v-if="(draft.roles[role.id] ?? role.default_selector) !== catalog.selectors[role.id]"
              class="muted"
            >
              角色分配尚未保存．
            </p>
            <p v-if="catalog.role_errors[role.id]" role="alert" data-llm-role-error>
              {{ catalog.role_errors[role.id]?.error }}
            </p>
            <AppButton
              :icon="Save"
              variant="primary"
              type="submit"
              :disabled="!canConfigure || busy"
              data-llm-action="save-role"
              >保存角色</AppButton
            >
          </form></AppPanel
        >
        <datalist id="llm-role-candidates">
          <option
            v-for="option in [...modelOptions, ...roleOptions]"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </datalist>
      </div>

      <div
        v-show="tab === 'raw'"
        id="llm-panel-raw"
        role="tabpanel"
        aria-labelledby="llm-tab-raw"
        class="tab-content"
      >
        <AppPanel title="原始配置"
          ><p class="warning">保存会整体替换模型与角色配置，通过校验后才会写入．</p>
          <form @submit.prevent="run(saveRaw)">
            <AppFormField id="llm-raw-models" label="模型与提供方 JSON"
              ><textarea
                id="llm-raw-models"
                v-model="rawModels"
                rows="18"
                spellcheck="false"
                :disabled="!canConfigure || busy"
                data-llm-raw-models
                @input="rawChanged = true"
              /></AppFormField
            ><AppFormField id="llm-raw-roles" label="角色 JSON"
              ><textarea
                id="llm-raw-roles"
                v-model="rawRoles"
                rows="12"
                spellcheck="false"
                :disabled="!canConfigure || busy"
                data-llm-raw-roles
                @input="rawChanged = true"
              /></AppFormField
            >
            <div class="actions">
              <AppButton
                :icon="Save"
                variant="primary"
                type="submit"
                :disabled="!canConfigure || busy"
                data-llm-action="save-raw"
                >保存配置</AppButton
              ><AppButton
                :icon="RefreshCw"
                :disabled="!canConfigure || busy"
                data-llm-action="sync-raw"
                @click="syncRaw"
                >载入表单草稿</AppButton
              >
            </div>
          </form></AppPanel
        >
      </div>
    </template>
  </section>
</template>

<style scoped>
.llm-settings {
  width: 100%;
  max-width: 56rem;
  color: var(--fg);
  text-align: left;
}
.section-heading,
.actions,
.settings-tabs {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  flex-wrap: wrap;
  gap: 8px;
}
.section-heading {
  justify-content: space-between;
}
.section-heading h2 {
  margin-block: 0 12px;
}
.settings-tabs {
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-subtle);
}
.tab-content,
.provider-models {
  display: grid;
  gap: 16px;
}
.actions {
  margin-top: 16px;
}
form {
  max-width: 42rem;
}
summary {
  cursor: pointer;
  padding-block: 12px;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.model-details + .model-details {
  border-top: 1px solid var(--border-subtle);
}
.summary,
.assignments,
.model-summary {
  display: grid;
  grid-template-columns: minmax(8rem, auto) minmax(0, 1fr);
  align-items: start;
  gap: 8px 16px;
  margin: 0;
}
dt {
  font-weight: 500;
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
small,
.muted,
.provider-status {
  color: var(--muted);
}
.assignments small,
.discovered-models small {
  display: block;
}
code {
  overflow-wrap: anywhere;
}
textarea {
  resize: vertical;
  font-family: monospace;
}
.discovered-models {
  list-style: none;
  padding: 0;
}
.discovered-models li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding-block: 12px;
  border-bottom: 1px solid var(--border-subtle);
}
[role="alert"],
.warning {
  color: var(--error);
}
@media (max-width: 560px) {
  .summary,
  .assignments,
  .model-summary {
    grid-template-columns: 1fr;
    gap: 4px;
  }
  dd {
    margin-bottom: 8px;
  }
}
</style>
