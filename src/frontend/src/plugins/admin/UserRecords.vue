<script setup lang="ts">
import { ref, shallowRef, watch } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";

type Permission = {
  name: string;
  label: string;
  allowed: boolean;
  allowed_by: string[];
  denied_by: string[];
};
type Entry = {
  id: number;
  created_at: string;
  bucket: string;
  delta: number;
  reason: string;
  ref_key: string | null;
};
const props = defineProps<{ kind: "permissions" | "ledger"; id: string; revision: number }>();
const bucket = ref("");
const refresh = ref(0);
const error = ref("");
const entries = shallowRef<Entry[]>();
const permissions = shallowRef<Permission[]>();

watch(
  () => [props.id, props.revision, bucket.value, refresh.value],
  async (_, __, cleanup) => {
    let stale = false;
    cleanup(() => {
      stale = true;
    });
    entries.value = permissions.value = undefined;
    error.value = "";
    const url = `/api/admin/users/${encodeURIComponent(props.id)}/${props.kind}`;
    try {
      if (props.kind === "permissions") {
        const data = await requestJson<{ permissions: Permission[] }>("GET", url);
        if (!stale) permissions.value = data.permissions;
      } else {
        const data = await requestJson<{ entries: Entry[] }>(
          "GET",
          url + (bucket.value ? `?bucket=${bucket.value}` : ""),
        );
        if (!stale) entries.value = data.entries;
      }
    } catch (cause) {
      if (!stale) error.value = String(cause);
    }
  },
  { immediate: true, flush: "sync" },
);
</script>

<template>
  <section>
    <AppSelect
      v-if="kind === 'ledger'"
      id="admin-ledger-bucket"
      v-model="bucket"
      aria-label="账本类型"
      :options="[
        { value: '', label: '全部类型' },
        { value: 'llm', label: 'LLM' },
        { value: 'stt', label: 'STT' },
      ]"
    />
    <AppButton type="button" @click="++refresh">刷新</AppButton>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-else-if="permissions">
      <table id="admin-permissions" :data-user-id="id">
        <thead>
          <tr>
            <th>权限</th>
            <th>最终结果</th>
            <th>允许角色</th>
            <th>禁止角色</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in permissions"
            :key="row.name"
            :data-permission="row.name"
            :data-allowed="String(row.allowed)"
          >
            <th scope="row">{{ row.label }}<br><code>{{ row.name }}</code></th>
            <td>
              {{
                row.allowed
                  ? "允许"
                  : row.denied_by.length
                    ? row.allowed_by.length
                      ? "禁止优先"
                      : "禁止"
                    : "未获允许"
              }}
            </td>
            <td data-source="allow">{{ row.allowed_by.join("、") || "—" }}</td>
            <td data-source="deny">{{ row.denied_by.join("、") || "—" }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else-if="entries">
      <table id="admin-ledger" :data-user-id="id">
        <caption>
          最近 100 条记录
        </caption>
        <thead>
          <tr>
            <th>时间</th>
            <th>类型</th>
            <th>变动</th>
            <th>原因</th>
            <th>关联标识</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="entry in entries" :key="entry.id" :data-entry-id="entry.id">
            <td>{{ entry.created_at }}</td>
            <td>{{ entry.bucket }}</td>
            <td>{{ entry.delta }}</td>
            <td>{{ entry.reason }}</td>
            <td>{{ entry.ref_key }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!entries.length">暂无记录．</p>
    </div>
    <p v-else role="status">正在加载…</p>
  </section>
</template>

<style scoped>
section > div {
  overflow: auto;
  max-height: 54vh;
}
th {
  position: sticky;
  top: 0;
  background: var(--surface);
}
tbody th {
  position: static;
  min-width: 12rem;
}
</style>
