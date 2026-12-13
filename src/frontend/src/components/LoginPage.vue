<script setup lang="ts">
import { KeyRound, Mail, Send, ShieldCheck } from "@lucide/vue";
import { computed, onUnmounted, ref } from "vue";
import ServerAdminPage from "../plugins/admin/ServerAdminPage.vue";
import { appStore } from "../stores/app";
import AppButton from "./AppButton.vue";
import AppFormField from "./AppFormField.vue";

const emit = defineEmits<{ authenticated: [] }>();

type LoginMode = "canvas" | "email";

const showAdminPanel = ref(false);
const mode = ref<LoginMode>("canvas");
const canvasToken = ref("");
const canvasBaseUrl = ref("https://oc.sjtu.edu.cn");
const showAdvanced = ref(false);

const email = ref("");
const code = ref("");
const sendingCode = ref(false);
const codeSentMessage = ref("");
const cooldown = ref(0);
let cooldownTimer: number | null = null;

const busy = ref(false);
const error = ref("");

const normalizedEmail = computed(() => email.value.trim().toLowerCase());
const emailValid = computed(() => /^[a-z0-9._%+-]+@sjtu\.edu\.cn$/.test(normalizedEmail.value));

function clearCooldownTimer(): void {
  if (cooldownTimer !== null) {
    window.clearInterval(cooldownTimer);
    cooldownTimer = null;
  }
}

function startCooldown(seconds: number): void {
  clearCooldownTimer();
  cooldown.value = Math.max(1, Math.floor(seconds));
  cooldownTimer = window.setInterval(() => {
    if (cooldown.value <= 1) {
      cooldown.value = 0;
      clearCooldownTimer();
    } else {
      cooldown.value -= 1;
    }
  }, 1000);
}

function switchMode(next: LoginMode): void {
  if (busy.value || sendingCode.value) return;
  mode.value = next;
  error.value = "";
}

async function sendCode(): Promise<void> {
  if (sendingCode.value || cooldown.value > 0) return;
  if (!emailValid.value) {
    error.value = "请输入后缀为 @sjtu.edu.cn 的邮箱地址。";
    return;
  }
  sendingCode.value = true;
  error.value = "";
  codeSentMessage.value = "";
  try {
    const res = await appStore.sendEmailCode(normalizedEmail.value);
    const mins = Math.max(1, Math.floor(res.expires_in / 60));
    codeSentMessage.value = `验证码已发送至 ${res.email}，请查收邮件（${mins} 分钟内有效）。`;
    startCooldown(res.cooldown);
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    sendingCode.value = false;
  }
}

async function submitCanvas(): Promise<void> {
  const token = canvasToken.value.trim();
  if (!token || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await appStore.login(token, canvasBaseUrl.value.trim());
    canvasToken.value = "";
    emit("authenticated");
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

async function submitEmail(): Promise<void> {
  if (busy.value) return;
  if (!emailValid.value) {
    error.value = "请输入后缀为 @sjtu.edu.cn 的邮箱地址。";
    return;
  }
  const cleanCode = code.value.trim();
  if (!cleanCode) {
    error.value = "请输入邮箱验证码。";
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await appStore.loginWithEmail(normalizedEmail.value, cleanCode);
    code.value = "";
    emit("authenticated");
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

onUnmounted(() => {
  clearCooldownTimer();
});
</script>

<template>
  <main v-if="showAdminPanel" class="admin-shell">
    <div class="admin-shell-inner">
      <ServerAdminPage show-back @back="showAdminPanel = false" />
    </div>
  </main>
  <main v-else class="login-shell">
    <section class="login-card" aria-labelledby="login-title">
      <header class="login-header">
        <img src="/static/favicon.svg" width="36" height="36" alt="">
        <div>
          <h1 id="login-title">登录 SJTU-Skipper</h1>
          <p class="subtitle">
            {{
              mode === "canvas"
                ? "使用交大 Canvas 访问令牌验证身份并开启独立工作区"
                : "使用 @sjtu.edu.cn 邮箱验证码验证身份并开启独立工作区"
            }}
          </p>
        </div>
      </header>

      <div class="mode-switcher" role="tablist" aria-label="登录方式">
        <button
          type="button"
          role="tab"
          class="mode-tab"
          :class="{ active: mode === 'canvas' }"
          :aria-selected="mode === 'canvas'"
          data-testid="login-mode-canvas"
          @click="switchMode('canvas')"
        >
          <span class="mode-title">校内学生登录</span>
          <span class="mode-note">Canvas Token</span>
        </button>
        <button
          type="button"
          role="tab"
          class="mode-tab"
          :class="{ active: mode === 'email' }"
          :aria-selected="mode === 'email'"
          data-testid="login-mode-email"
          @click="switchMode('email')"
        >
          <span class="mode-title">非校内学生登录</span>
          <span class="mode-note">(仅支持本地视频课/可获取的远程URL视频课)</span>
        </button>
      </div>

      <p v-if="error" class="login-error" role="alert">{{ error }}</p>
      <p v-if="mode === 'email' && codeSentMessage" class="login-info" role="status">
        {{ codeSentMessage }}
      </p>

      <form v-if="mode === 'canvas'" class="login-form" @submit.prevent="submitCanvas">
        <AppFormField id="login-canvas-token" label="Canvas Access Token">
          <input
            id="login-canvas-token"
            v-model="canvasToken"
            type="password"
            autocomplete="current-password"
            placeholder="在 Canvas → 账户 → 设置 → 已批准的集成 中生成令牌"
            required
            :disabled="busy"
          >
        </AppFormField>

        <div class="advanced-toggle">
          <AppButton type="button" variant="text" size="sm" @click="showAdvanced = !showAdvanced">
            {{ showAdvanced ? "收起高级选项" : "自定义 Canvas 地址" }}
          </AppButton>
        </div>

        <AppFormField v-if="showAdvanced" id="login-canvas-url" label="Canvas 服务地址">
          <input
            id="login-canvas-url"
            v-model="canvasBaseUrl"
            type="url"
            placeholder="https://oc.sjtu.edu.cn"
            :disabled="busy"
          >
        </AppFormField>

        <div class="security-hint">
          <ShieldCheck :size="16" aria-hidden="true" />
          <span>令牌采用服务端主密钥对称加密存储，仅用于为您拉取课表与课堂录播。</span>
        </div>

        <AppButton
          type="submit"
          variant="primary"
          :icon="KeyRound"
          :busy="busy"
          :disabled="!canvasToken.trim() || busy"
          class="submit-btn"
        >
          {{ busy ? "正在验证 Canvas 身份…" : "验证并登录" }}
        </AppButton>
      </form>

      <form v-else class="login-form" @submit.prevent="submitEmail">
        <AppFormField id="login-sjtu-email" label="交大邮箱" hint="仅支持 @sjtu.edu.cn 后缀邮箱">
          <input
            id="login-sjtu-email"
            v-model="email"
            type="email"
            autocomplete="email"
            placeholder="name@sjtu.edu.cn"
            required
            :disabled="busy"
          >
        </AppFormField>

        <AppFormField id="login-email-code" label="邮箱验证码">
          <div class="code-row">
            <input
              id="login-email-code"
              v-model="code"
              type="text"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="12"
              placeholder="6 位数字验证码"
              required
              :disabled="busy"
            >
            <AppButton
              type="button"
              variant="secondary"
              :icon="Send"
              :busy="sendingCode"
              :disabled="sendingCode || cooldown > 0 || !emailValid || busy"
              class="send-code-btn"
              data-testid="send-email-code-btn"
              @click="sendCode"
            >
              {{ cooldown > 0 ? `${cooldown}s 后重试` : sendingCode ? "发送中…" : "发送验证码" }}
            </AppButton>
          </div>
        </AppFormField>

        <div class="security-hint">
          <Mail :size="16" aria-hidden="true" />
          <span>非校内模式不连接 Canvas，登录后可上传本地视频或添加远程 URL 视频课程。</span>
        </div>

        <AppButton
          type="submit"
          variant="primary"
          :icon="KeyRound"
          :busy="busy"
          :disabled="!emailValid || !code.trim() || busy"
          class="submit-btn"
          data-testid="email-login-submit"
        >
          {{ busy ? "正在验证登录…" : "验证并登录" }}
        </AppButton>
      </form>

      <div class="admin-entry">
        <AppButton
          type="button"
          variant="text"
          size="sm"
          data-testid="open-server-admin-btn"
          @click="showAdminPanel = true"
        >
          服务端管理登录
        </AppButton>
      </div>
    </section>
  </main>
</template>

<style scoped>
.login-shell {
  display: grid;
  min-height: 100vh;
  place-items: center;
  padding: 24px 16px;
  background: var(--bg, var(--surface));
  color: var(--fg);
}
.login-card {
  width: min(100%, 480px);
  padding: 28px;
  border: 1px solid var(--border);
  border-radius: 16px;
  background: var(--layer, var(--surface));
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.08);
}
.login-header {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 18px;
}
.login-header h1 {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 700;
}
.subtitle {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 0.85rem;
}
.mode-switcher {
  display: grid;
  grid-template-columns: 1fr 1.35fr;
  gap: 8px;
  margin-bottom: 18px;
  padding: 4px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: var(--surface);
}
.mode-tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: var(--fg);
  text-align: left;
  cursor: pointer;
  transition:
    background 150ms ease,
    border-color 150ms ease;
}
.mode-tab:hover {
  background: var(--hover);
}
.mode-tab.active {
  background: var(--accent-soft);
  border-color: var(--accent);
}
.mode-title {
  font-size: 0.85rem;
  font-weight: 600;
  line-height: 1.3;
  color: var(--fg);
}
.mode-tab.active .mode-title {
  color: var(--selected-text);
}
.mode-note {
  font-size: 0.72rem;
  font-weight: 400;
  line-height: 1.3;
  color: var(--muted);
}
.login-error {
  margin: 0 0 16px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--error);
  color: var(--error);
  font-size: 0.85rem;
}
.login-info {
  margin: 0 0 16px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--accent);
  background: var(--accent-soft);
  color: var(--selected-text);
  font-size: 0.82rem;
}
.login-form {
  display: grid;
  gap: 14px;
}
.login-form input {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  color: var(--fg);
  font-size: 0.9rem;
}
.code-row {
  display: flex;
  align-items: stretch;
  gap: 8px;
}
.code-row input {
  flex: 1;
  min-width: 0;
}
.send-code-btn {
  flex-shrink: 0;
  white-space: nowrap;
}
.advanced-toggle {
  display: flex;
  justify-content: flex-end;
}
.security-hint {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--hover);
  color: var(--muted);
  font-size: 0.8rem;
  line-height: 1.45;
}
.security-hint svg {
  flex-shrink: 0;
  margin-top: 2px;
  color: var(--accent);
}
.submit-btn {
  width: 100%;
  justify-content: center;
}
.admin-entry {
  display: flex;
  justify-content: center;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border-subtle);
}
.admin-shell {
  min-height: 100vh;
  background: var(--bg, var(--surface));
  padding: 20px;
}
.admin-shell-inner {
  max-width: 1080px;
  margin: 0 auto;
}
</style>
