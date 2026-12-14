<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppPanel from "../../components/AppPanel.vue";
import { appStore } from "../../stores/app";

type Config = {
  enabled: boolean;
  endpoint: string;
  service_name: string;
  headers: Record<string, string>;
  traces: boolean;
  metrics: boolean;
  logs: boolean;
  export_interval_seconds: number;
};
const config = ref<Config>();
const pairs = ref<[string, string][]>([]);
const writable = computed(() => appStore.can("admin.settings.write"));
const error = ref("");
const busy = ref(false);
const saved = ref(false);
const path = "/api/admin/telemetry";
async function sync(save: boolean) {
  busy.value = true;
  saved.value = false;
  error.value = "";
  try {
    const headers = Object.fromEntries(pairs.value.map(([key, value]) => [key.trim(), value]));
    if (Object.hasOwn(headers, "") || Object.keys(headers).length !== pairs.value.length) {
      error.value = "请求头名称不能为空或重复．";
      return;
    }
    config.value = save
      ? await requestJson<Config>("PUT", path, { ...config.value, headers })
      : await requestJson<Config>("GET", path);
    pairs.value = Object.entries(config.value.headers);
    saved.value = save;
  } catch (cause) {
    error.value = String(cause);
  } finally {
    busy.value = false;
  }
}
onMounted(() => sync(false));
</script>

<template>
  <AppPanel title="遥测">
    <form v-if="config" id="admin-telemetry" @submit.prevent="sync(true)" @input="saved = false">
      <fieldset :disabled="busy || !writable">
        <label><input v-model="config.enabled" name="enabled" type="checkbox">启用遥测</label>
        <label>接收地址 <input v-model="config.endpoint" name="endpoint" type="url"></label>
        <label>服务名称 <input v-model="config.service_name" name="service_name"></label>
        <label
          >导出间隔（秒）
          <input
            v-model.number="config.export_interval_seconds"
            name="export_interval_seconds"
            type="number"
            min="1"
            required
          ></label
        >
        <div>
          <label><input v-model="config.traces" name="traces" type="checkbox">链路跟踪</label>
          <label><input v-model="config.metrics" name="metrics" type="checkbox">指标</label>
          <label><input v-model="config.logs" name="logs" type="checkbox">日志</label>
        </div>
        <div v-for="(pair, index) in pairs" :key="index">
          <input
            v-model="pair[0]"
            required
            :aria-label="`请求头名称 ${index + 1}`"
            name="header-name"
          >
          <input v-model="pair[1]" :aria-label="`请求头值 ${index + 1}`" name="header-value">
          <AppButton
            v-if="writable"
            type="button"
            @click="
              pairs.splice(index, 1);
              saved = false;
            "
            >移除</AppButton
          >
        </div>
        <div v-if="writable">
          <AppButton
            id="admin-header-add"
            type="button"
            @click="
              pairs.push(['', '']);
              saved = false;
            "
            >新增请求头</AppButton
          >
          <AppButton type="submit" :busy="busy">保存遥测配置</AppButton>
        </div>
      </fieldset>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="saved" role="status">遥测配置已保存．</p>
  </AppPanel>
</template>

<style scoped>
fieldset {
  display: grid;
  gap: 14px;
  border: 0;
  min-width: 0;
}
fieldset div {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
input {
  max-width: 100%;
}
</style>
