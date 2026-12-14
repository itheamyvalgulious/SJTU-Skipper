<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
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
const form = ref<HTMLFormElement>();
defineExpose({
  busy,
  saveable: computed(() => writable.value && !!config.value),
  save: () => form.value?.requestSubmit(),
});
</script>

<template>
  <AppPanel title="遥测">
    <form
      v-if="config"
      ref="form"
      id="admin-telemetry"
      @submit.prevent="sync(true)"
      @input="saved = false"
    >
      <fieldset :disabled="busy || !writable">
        <AppFormField id="telemetry-enabled" label="启用遥测" checkbox>
          <input id="telemetry-enabled" v-model="config.enabled" name="enabled" type="checkbox">
        </AppFormField>
        <AppFormField id="telemetry-endpoint" label="接收地址">
          <input id="telemetry-endpoint" v-model="config.endpoint" name="endpoint" type="url">
        </AppFormField>
        <AppFormField id="telemetry-service" label="服务名称">
          <input id="telemetry-service" v-model="config.service_name" name="service_name">
        </AppFormField>
        <AppFormField id="telemetry-interval" label="导出间隔（秒）" compact>
          <input
            id="telemetry-interval"
            v-model.number="config.export_interval_seconds"
            name="export_interval_seconds"
            type="number"
            min="1"
            required
          >
        </AppFormField>
        <AppFormField id="telemetry-traces" label="链路跟踪" checkbox>
          <input id="telemetry-traces" v-model="config.traces" name="traces" type="checkbox">
        </AppFormField>
        <AppFormField id="telemetry-metrics" label="指标" checkbox>
          <input id="telemetry-metrics" v-model="config.metrics" name="metrics" type="checkbox">
        </AppFormField>
        <AppFormField id="telemetry-logs" label="日志" checkbox>
          <input id="telemetry-logs" v-model="config.logs" name="logs" type="checkbox">
        </AppFormField>
        <div class="header-row" v-for="(pair, index) in pairs" :key="index">
          <AppFormField
            v-for="(name, i) in ['名称', '值']"
            :key="name"
            :id="'header-' + index + '-' + i"
            :label="'请求头' + name + ' ' + (index + 1)"
            ><input
              :id="'header-' + index + '-' + i"
              v-model="pair[i]"
              :required="i === 0"
              :name="i === 0 ? 'header-name' : 'header-value'"
            ></AppFormField
          >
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
        <div class="actions" v-if="writable">
          <AppButton
            id="admin-header-add"
            type="button"
            @click="
              pairs.push(['', '']);
              saved = false;
            "
            >新增请求头</AppButton
          >
        </div>
      </fieldset>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="saved" role="status">遥测配置已保存．</p>
  </AppPanel>
</template>

<style scoped>
fieldset {
  padding: 0;
  margin: 0;
  border: 0;
  min-width: 0;
}
.header-row .app-form-field {
  flex: 1 1 9rem;
  margin: 0;
}
.header-row,
.actions {
  align-items: end;
  margin-top: 14px;
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
input {
  max-width: 100%;
}
</style>
