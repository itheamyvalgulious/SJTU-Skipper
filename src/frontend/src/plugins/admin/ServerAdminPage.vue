<script setup lang="ts">
import { ArrowLeft, KeyRound, LogOut, Save, Shield, Sparkles, Users } from "@lucide/vue";
import { computed, onMounted, reactive, ref, shallowRef } from "vue";
import { requestJson } from "../../api/client";
import type {
  JsonObject,
  JsonPrimitive,
  JsonValue,
  SettingDefinition,
  SettingsGroup,
  SettingsResponse,
} from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";

interface AdminAuthStatus {
  authenticated: boolean;
  username: string | null;
}

interface AdminUserRow {
  id: string;
  canvas_user_id: string;
  login_id: string;
  display_name: string;
  auth_mode: string;
  status: string;
}

interface AdminPlatformLLM {
  provider_id: string;
  base_url: string;
  api: string;
  api_key_configured: boolean;
  models: JsonObject;
  roles: Record<string, string>;
}

const props = defineProps<{
  showBack?: boolean;
}>();

const emit = defineEmits<{
  back: [];
}>();

const checkingAuth = ref(true);
const authenticated = ref(false);
const adminUsername = ref("");

const loginUsername = ref("admin");
const loginPassword = ref("");
const loginBusy = ref(false);
const loginError = ref("");

const activeTab = ref<"settings" | "llm" | "users">("settings");
const error = ref("");
const notice = ref("");

// Server settings state
const schema = shallowRef<SettingsGroup[]>([]);
const values = reactive<JsonObject>({});
const settingsBusy = ref(false);
const selectedGroup = ref("");

// Platform LLM state
const llmProviderId = ref("platform");
const llmBaseUrl = ref("");
const llmApi = ref("openai-completions");
const llmApiKey = ref("");
const llmApiKeyConfigured = ref(false);
const llmModelsJson = ref("{}");
const llmRolesJson = ref("{}");
const llmBusy = ref(false);

// Users & quota state
const users = shallowRef<AdminUserRow[]>([]);
const usersBusy = ref(false);
const selectedUserId = ref("");
const creditBucket = ref<"stt" | "llm">("llm");
const creditMode = ref<"delta" | "balance">("delta");
const creditAmount = ref(10000);
const creditReason = ref("admin_adjust");
const creditBusy = ref(false);

const visibleGroups = computed(() =>
  schema.value
    .map((group) => ({
      name: group.name,
      items: group.items.filter((item) => !item.hidden && item.type !== "action"),
    }))
    .filter((group) => group.items.length > 0),
);

const activeGroupName = computed(() =>
  visibleGroups.value.some((group) => group.name === selectedGroup.value)
    ? selectedGroup.value
    : (visibleGroups.value[0]?.name ?? ""),
);

const activeGroup = computed(() =>
  visibleGroups.value.find((group) => group.name === activeGroupName.value),
);

const activeSections = computed(() => {
  const sections = new Map<string, SettingDefinition[]>();
  for (const item of activeGroup.value?.items ?? []) {
    const bucket = sections.get(item.section);
    if (bucket) bucket.push(item);
    else sections.set(item.section, [item]);
  }
  return Array.from(sections, ([name, items]) => ({ name, items }));
});

function applyServerSettings(response: SettingsResponse): void {
  schema.value = response.groups;
  for (const key of Object.keys(values)) delete values[key];
  Object.assign(values, response.values);
  for (const group of response.groups) {
    for (const item of group.items) {
      if (!(item.key in values)) values[item.key] = item.default;
      if (item.type === "json") {
        values[item.key] = JSON.stringify(values[item.key], null, 2);
      }
    }
  }
}

async function loadAllAdminData(): Promise<void> {
  error.value = "";
  const [settingsRes, llmRes, usersRes] = await Promise.all([
    requestJson<SettingsResponse>("GET", "/api/admin/settings"),
    requestJson<AdminPlatformLLM>("GET", "/api/admin/platform-llm"),
    requestJson<{ users: AdminUserRow[] }>("GET", "/api/admin/users"),
  ]);
  applyServerSettings(settingsRes);
  llmProviderId.value = llmRes.provider_id || "platform";
  llmBaseUrl.value = llmRes.base_url || "";
  llmApi.value = llmRes.api || "openai-completions";
  llmApiKey.value = "";
  llmApiKeyConfigured.value = Boolean(llmRes.api_key_configured);
  llmModelsJson.value = JSON.stringify(llmRes.models ?? {}, null, 2);
  llmRolesJson.value = JSON.stringify(llmRes.roles ?? {}, null, 2);
  users.value = usersRes.users ?? [];
  if (!selectedUserId.value && users.value.length > 0) {
    selectedUserId.value = users.value[0]?.id ?? "";
  }
}

async function checkAuth(): Promise<void> {
  checkingAuth.value = true;
  error.value = "";
  try {
    const status = await requestJson<AdminAuthStatus>("GET", "/api/admin/auth/me");
    authenticated.value = Boolean(status.authenticated);
    adminUsername.value = status.username ?? "";
    if (authenticated.value) {
      await loadAllAdminData();
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    checkingAuth.value = false;
  }
}

async function submitAdminLogin(): Promise<void> {
  loginBusy.value = true;
  loginError.value = "";
  try {
    const res = await requestJson<{ ok: boolean; username: string }>(
      "POST",
      "/api/admin/auth/login",
      {
        username: loginUsername.value.trim(),
        password: loginPassword.value,
      },
    );
    authenticated.value = true;
    adminUsername.value = res.username;
    loginPassword.value = "";
    await loadAllAdminData();
  } catch (cause) {
    loginError.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loginBusy.value = false;
  }
}

async function logoutAdmin(): Promise<void> {
  await requestJson("POST", "/api/admin/auth/logout");
  authenticated.value = false;
  adminUsername.value = "";
  notice.value = "";
}

async function saveServerSettings(): Promise<void> {
  settingsBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const payload: JsonObject = { ...values };
    for (const group of schema.value) {
      for (const item of group.items) {
        if (item.readonly || item.type === "action") {
          delete payload[item.key];
          continue;
        }
        if (item.type === "json") {
          payload[item.key] = JSON.parse(String(payload[item.key] ?? "null")) as JsonValue;
        }
        if (item.nullable && payload[item.key] === "") {
          payload[item.key] = null;
        }
      }
    }
    const res = await requestJson<SettingsResponse>("PUT", "/api/admin/settings", {
      values: payload,
    });
    applyServerSettings(res);
    notice.value = "服务端配置已保存并即时生效。";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    settingsBusy.value = false;
  }
}

async function savePlatformLLM(): Promise<void> {
  llmBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const models = JSON.parse(llmModelsJson.value) as JsonObject;
    const roles = JSON.parse(llmRolesJson.value) as Record<string, string>;
    const body: Record<string, unknown> = {
      provider_id: llmProviderId.value.trim() || "platform",
      base_url: llmBaseUrl.value.trim(),
      api: llmApi.value.trim() || "openai-completions",
      models,
      roles,
    };
    if (llmApiKey.value.trim()) {
      body.api_key = llmApiKey.value.trim();
    }
    const res = await requestJson<AdminPlatformLLM>("PUT", "/api/admin/platform-llm", body);
    llmProviderId.value = res.provider_id;
    llmBaseUrl.value = res.base_url;
    llmApi.value = res.api;
    llmApiKey.value = "";
    llmApiKeyConfigured.value = Boolean(res.api_key_configured);
    llmModelsJson.value = JSON.stringify(res.models ?? {}, null, 2);
    llmRolesJson.value = JSON.stringify(res.roles ?? {}, null, 2);
    notice.value = "平台默认模型配置已更新并同步至运行时。";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    llmBusy.value = false;
  }
}

async function adjustUserCredits(): Promise<void> {
  if (!selectedUserId.value) return;
  creditBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const body: Record<string, unknown> = {
      bucket: creditBucket.value,
      reason: creditReason.value.trim() || "admin_adjust",
    };
    if (creditMode.value === "delta") body.delta = Number(creditAmount.value);
    else body.balance = Number(creditAmount.value);

    const res = await requestJson<{
      ok: boolean;
      user_id: string;
      credits: { stt: number; llm: number };
    }>("POST", `/api/admin/users/${encodeURIComponent(selectedUserId.value)}/credits`, body);
    notice.value = `用户 #${res.user_id} 额度已更新：STT ${res.credits.stt}s / LLM ${res.credits.llm}`;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    creditBusy.value = false;
  }
}

async function reloadUsers(): Promise<void> {
  usersBusy.value = true;
  error.value = "";
  try {
    const res = await requestJson<{ users: AdminUserRow[] }>("GET", "/api/admin/users");
    users.value = res.users ?? [];
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    usersBusy.value = false;
  }
}

onMounted(() => {
  void checkAuth();
});
</script>

<template>
  <main class="admin-page">
    <header class="admin-header">
      <div class="title-wrap">
        <AppButton
          v-if="props.showBack"
          type="button"
          variant="text"
          size="sm"
          :icon="ArrowLeft"
          @click="emit('back')"
        >
          返回
        </AppButton>
        <h1>服务端管理</h1>
      </div>
      <div v-if="authenticated" class="admin-status">
        <span>管理员：<strong>{{ adminUsername }}</strong></span>
        <AppButton type="button" variant="secondary" size="sm" :icon="LogOut" @click="logoutAdmin">
          退出管理员登录
        </AppButton>
      </div>
    </header>

    <p v-if="checkingAuth" class="muted">正在检查管理员会话…</p>

    <section v-else-if="!authenticated" class="admin-login-box">
      <AppPanel title="独立管理员登录">
        <p class="hint">
          该面板管理任务配额并发池、平台默认模型、学情向量服务、STT 运维参数及全站用户额度，需使用
          <code>./config.yaml</code> 中配置的独立管理员用户名与密码登录。
        </p>
        <p v-if="loginError" class="error" role="alert">{{ loginError }}</p>
        <form class="admin-login-form" @submit.prevent="submitAdminLogin">
          <AppFormField id="admin-login-user" label="管理员用户名">
            <input
              id="admin-login-user"
              v-model="loginUsername"
              type="text"
              autocomplete="username"
              required
              :disabled="loginBusy"
            >
          </AppFormField>
          <AppFormField id="admin-login-pass" label="管理员密码">
            <input
              id="admin-login-pass"
              v-model="loginPassword"
              type="password"
              autocomplete="current-password"
              required
              :disabled="loginBusy"
            >
          </AppFormField>
          <AppButton type="submit" variant="primary" :icon="KeyRound" :busy="loginBusy">
            {{ loginBusy ? "正在验证…" : "登录服务端面板" }}
          </AppButton>
        </form>
      </AppPanel>
    </section>

    <template v-else>
      <nav class="admin-tabs" aria-label="服务端管理分区">
        <button
          type="button"
          :aria-current="activeTab === 'settings' ? 'page' : undefined"
          @click="activeTab = 'settings'"
        >
          <Shield :size="15" aria-hidden="true" />服务端配置
        </button>
        <button
          type="button"
          :aria-current="activeTab === 'llm' ? 'page' : undefined"
          @click="activeTab = 'llm'"
        >
          <Sparkles :size="15" aria-hidden="true" />平台默认模型
        </button>
        <button
          type="button"
          :aria-current="activeTab === 'users' ? 'page' : undefined"
          @click="activeTab = 'users'"
        >
          <Users :size="15" aria-hidden="true" />用户与额度管理
        </button>
      </nav>

      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="notice" class="notice" role="status">{{ notice }}</p>

      <div v-if="activeTab === 'settings'" class="settings-layout">
        <nav class="settings-categories" aria-label="服务端设置分组">
          <button
            v-for="group in visibleGroups"
            :key="group.name"
            type="button"
            :aria-current="group.name === activeGroupName ? 'page' : undefined"
            @click="selectedGroup = group.name"
          >
            {{ group.name }}
          </button>
        </nav>
        <div class="settings-content">
          <div class="panel-actions">
            <AppButton
              type="button"
              variant="primary"
              :icon="Save"
              :busy="settingsBusy"
              @click="saveServerSettings"
            >
              保存服务端配置
            </AppButton>
          </div>
          <AppPanel v-if="activeGroup" :key="activeGroup.name" :title="activeGroup.name">
            <section v-for="section in activeSections" :key="section.name" class="settings-section">
              <h3 v-if="section.name">{{ section.name }}</h3>
              <AppFormField
                v-for="item in section.items"
                :key="item.key"
                :id="`admin-setting-${item.key}`"
                :label="item.label"
                :description="item.description"
                :checkbox="item.type === 'bool'"
                :compact="item.type === 'int' || item.type === 'float'"
              >
                <input
                  v-if="item.type === 'bool'"
                  :id="`admin-setting-${item.key}`"
                  v-model="values[item.key]"
                  type="checkbox"
                >
                <AppSelect
                  v-else-if="item.type === 'select'"
                  :id="`admin-setting-${item.key}`"
                  :model-value="values[item.key] as JsonPrimitive"
                  :options="item.options"
                  :aria-label="item.label"
                  @update:model-value="values[item.key] = $event"
                />
                <textarea
                  v-else-if="item.type === 'text' || item.type === 'json'"
                  :id="`admin-setting-${item.key}`"
                  :value="String(values[item.key] ?? '')"
                  :placeholder="item.placeholder"
                  @input="values[item.key] = ($event.target as HTMLTextAreaElement).value"
                />
                <input
                  v-else
                  :id="`admin-setting-${item.key}`"
                  v-model="values[item.key]"
                  :type="
                    item.secret
                      ? 'password'
                      : item.type === 'int' || item.type === 'float'
                        ? 'number'
                        : 'text'
                  "
                  :step="item.type === 'float' ? 'any' : undefined"
                  :placeholder="item.placeholder"
                >
              </AppFormField>
            </section>
          </AppPanel>
        </div>
      </div>

      <section v-else-if="activeTab === 'llm'" class="llm-admin">
        <AppPanel title="平台默认模型与 API Key">
          <div class="form-grid">
            <AppFormField id="platform-llm-pid" label="Provider ID">
              <input id="platform-llm-pid" v-model="llmProviderId" type="text">
            </AppFormField>
            <AppFormField id="platform-llm-url" label="Base URL">
              <input id="platform-llm-url" v-model="llmBaseUrl" type="url">
            </AppFormField>
            <AppFormField id="platform-llm-api" label="API 协议">
              <input id="platform-llm-api" v-model="llmApi" type="text">
            </AppFormField>
            <AppFormField
              id="platform-llm-key"
              label="平台 API Key"
              :description="
                llmApiKeyConfigured ? '已配置平台密钥；留空表示保持不变。' : '尚未配置平台密钥。'
              "
            >
              <input
                id="platform-llm-key"
                v-model="llmApiKey"
                type="password"
                placeholder="输入新 Key 以覆盖，留空保留原值"
              >
            </AppFormField>
            <AppFormField id="platform-llm-models" label="模型定义 JSON（models）">
              <textarea id="platform-llm-models" v-model="llmModelsJson" class="mono-area" />
            </AppFormField>
            <AppFormField id="platform-llm-roles" label="默认角色路由 JSON（roles）">
              <textarea id="platform-llm-roles" v-model="llmRolesJson" class="mono-area" />
            </AppFormField>
            <div>
              <AppButton
                type="button"
                variant="primary"
                :icon="Save"
                :busy="llmBusy"
                @click="savePlatformLLM"
              >
                保存平台模型配置
              </AppButton>
            </div>
          </div>
        </AppPanel>
      </section>

      <section v-else class="users-admin">
        <AppPanel title="用户额度调整">
          <div class="credit-form">
            <AppFormField id="admin-credit-user" label="目标用户">
              <select id="admin-credit-user" v-model="selectedUserId">
                <option v-for="u in users" :key="u.id" :value="u.id">
                  #{{ u.id }} · {{ u.display_name || u.login_id }} ({{ u.auth_mode }})
                </option>
              </select>
            </AppFormField>
            <AppFormField id="admin-credit-bucket" label="额度类型">
              <select id="admin-credit-bucket" v-model="creditBucket">
                <option value="llm">LLM Credits</option>
                <option value="stt">STT 秒数</option>
              </select>
            </AppFormField>
            <AppFormField id="admin-credit-mode" label="操作方式">
              <select id="admin-credit-mode" v-model="creditMode">
                <option value="delta">增减差值 (delta)</option>
                <option value="balance">直接设为余额 (balance)</option>
              </select>
            </AppFormField>
            <AppFormField id="admin-credit-amount" label="数值">
              <input id="admin-credit-amount" v-model.number="creditAmount" type="number">
            </AppFormField>
            <AppFormField id="admin-credit-reason" label="原因备注">
              <input id="admin-credit-reason" v-model="creditReason" type="text">
            </AppFormField>
            <div class="credit-actions">
              <AppButton
                type="button"
                variant="primary"
                :busy="creditBusy"
                @click="adjustUserCredits"
              >
                应用额度变更
              </AppButton>
              <AppButton type="button" variant="secondary" :busy="usersBusy" @click="reloadUsers">
                刷新用户列表
              </AppButton>
            </div>
          </div>
        </AppPanel>

        <AppPanel title="已注册用户列表">
          <table class="users-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>登录方式</th>
                <th>登录标识</th>
                <th>显示名称</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="u in users" :key="u.id">
                <td>#{{ u.id }}</td>
                <td>{{ u.auth_mode }}</td>
                <td>{{ u.login_id }}</td>
                <td>{{ u.display_name }}</td>
                <td>{{ u.status }}</td>
              </tr>
            </tbody>
          </table>
        </AppPanel>
      </section>
    </template>
  </main>
</template>

<style scoped>
.admin-page {
  padding: 1.25rem;
  color: var(--fg);
  min-width: 0;
}
.admin-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}
.admin-header h1 {
  margin: 0;
  font-size: 1.35rem;
}
.admin-status {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 0.9rem;
}
.admin-login-box {
  max-width: 460px;
  margin-top: 24px;
}
.admin-login-form,
.form-grid {
  display: grid;
  gap: 14px;
}
.hint,
.muted {
  color: var(--muted);
  font-size: 0.88rem;
}
.admin-tabs {
  display: flex;
  gap: 8px;
  margin: 16px 0;
  border-bottom: 1px solid var(--border);
  padding-bottom: 8px;
}
.admin-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.admin-tabs button[aria-current="page"] {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--selected-text);
  font-weight: 600;
}
.settings-layout {
  display: grid;
  grid-template-columns: 168px minmax(0, 1fr);
  align-items: start;
  gap: 20px;
}
.settings-categories {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.settings-categories button {
  min-height: 36px;
  padding: 8px 12px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--muted);
  text-align: left;
}
.settings-categories button[aria-current="page"] {
  background: var(--accent-soft);
  color: var(--selected-text);
  font-weight: 600;
}
.settings-content {
  min-width: 0;
}
.panel-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 12px;
}
.settings-section + .settings-section {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--border-subtle);
}
.settings-section h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
}
input:not([type="checkbox"]),
select,
textarea {
  width: 100%;
  padding: 0.5rem;
}
.mono-area {
  min-height: 180px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.82rem;
}
.credit-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  align-items: end;
}
.credit-actions {
  display: flex;
  gap: 8px;
}
.users-admin {
  display: grid;
  gap: 16px;
}
.users-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.88rem;
}
.users-table th,
.users-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: left;
}
.error {
  color: var(--error);
}
.notice {
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--selected-text);
  font-size: 0.88rem;
}
</style>
