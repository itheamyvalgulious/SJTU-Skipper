<script setup lang="ts">
import { KeyRound, ShieldCheck } from "@lucide/vue";
import { ref } from "vue";
import AppButton from "./AppButton.vue";
import AppFormField from "./AppFormField.vue";
import { appStore } from "../stores/app";

const emit = defineEmits<{ authenticated: [] }>();

const canvasToken = ref("");
const canvasBaseUrl = ref("https://oc.sjtu.edu.cn");
const showAdvanced = ref(false);
const busy = ref(false);
const error = ref("");

async function submit(): Promise<void> {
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
</script>

<template>
  <main class="login-shell">
    <section class="login-card" aria-labelledby="login-title">
      <header class="login-header">
        <img src="/static/favicon.svg" width="36" height="36" alt="" />
        <div>
          <h1 id="login-title">登录 SJTU-Skipper</h1>
          <p class="subtitle">使用交大 Canvas 访问令牌验证身份并开启独立工作区</p>
        </div>
      </header>

      <p v-if="error" class="login-error" role="alert">{{ error }}</p>

      <form class="login-form" @submit.prevent="submit">
        <AppFormField id="login-canvas-token" label="Canvas Access Token">
          <input
            id="login-canvas-token"
            v-model="canvasToken"
            type="password"
            autocomplete="current-password"
            placeholder="在 Canvas → 账户 → 设置 → 已批准的集成 中生成令牌"
            required
            :disabled="busy"
          />
        </AppFormField>

        <div class="advanced-toggle">
          <AppButton
            type="button"
            variant="text"
            size="sm"
            @click="showAdvanced = !showAdvanced"
          >
            {{ showAdvanced ? "收起高级选项" : "自定义 Canvas 地址" }}
          </AppButton>
        </div>

        <AppFormField
          v-if="showAdvanced"
          id="login-canvas-url"
          label="Canvas 服务地址"
        >
          <input
            id="login-canvas-url"
            v-model="canvasBaseUrl"
            type="url"
            placeholder="https://oc.sjtu.edu.cn"
            :disabled="busy"
          />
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
  width: min(100%, 440px);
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
  margin-bottom: 20px;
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
.login-error {
  margin: 0 0 16px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--error);
  color: var(--error);
  font-size: 0.85rem;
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
</style>
