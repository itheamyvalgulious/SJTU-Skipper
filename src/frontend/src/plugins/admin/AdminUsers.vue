<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { computed, onMounted, ref, shallowRef, watch } from "vue";
import { requestJson } from "../../api/client";
import type { UserInfo } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";
import { appStore } from "../../stores/app";
import UserRecords from "./UserRecords.vue";

const props = defineProps<{ roles: string[]; revision: number }>();
const users = shallowRef<UserInfo[]>([]);
const id = ref("");
const user = computed(() => users.value.find((u) => u.id === id.value));
const options = computed(() =>
  users.value.map((u) => ({ value: u.id, label: `#${u.id} ${u.display_name || u.login_id}` })),
);
const draft = ref<string[]>([]);
const error = ref("");
const notice = ref("");
const busy = ref(false);
const recordsRevision = ref(0);
const bucket = ref("llm");
const mode = ref("delta");
const amount = ref(0);
const reason = ref("admin_adjust");
const permissions = ref(false);
const ledger = ref(false);
const canRead = computed(() => appStore.can("admin.roles.read"));
const canAssign = computed(
  () => canRead.value && appStore.can("admin.roles.assign") && props.roles.length > 0,
);

watch(
  user,
  (selected) => {
    draft.value = selected?.roles.slice() ?? [];
    error.value = notice.value = "";
    amount.value = 0;
    reason.value = "admin_adjust";
  },
  { flush: "sync" },
);

async function run(action: "load" | "roles" | "credits") {
  if (busy.value || !appStore.can("admin.users.read")) return;
  if (action === "roles" && !canAssign.value) return;
  if (action === "credits" && !appStore.can("admin.credits.adjust")) return;
  busy.value = true;
  error.value = notice.value = "";
  try {
    const target = user.value;
    const path = `/api/admin/users/${encodeURIComponent(id.value)}`;
    if (action === "load") {
      users.value = (await requestJson<{ users: UserInfo[] }>("GET", "/api/admin/users")).users;
      if (!user.value) id.value = users.value[0]?.id ?? "";
    } else if (target && action === "roles") {
      const updated = await requestJson<UserInfo>("PUT", `${path}/roles`, {
        before: target.roles,
        roles: draft.value,
      });
      users.value = users.value.map((u) => (u.id === updated.id ? updated : u));
      notice.value = "用户角色已保存．";
    } else if (target) {
      const result = await requestJson<{ credits: { stt: number; llm: number } }>(
        "POST",
        `${path}/credits`,
        {
          bucket: bucket.value,
          [mode.value]: amount.value,
          reason: reason.value.trim() || "admin_adjust",
        },
      );
      notice.value = `用户 #${target.id} 余额：STT ${result.credits.stt} 秒，LLM ${result.credits.llm}`;
    }
    ++recordsRevision.value;
    if (action === "credits" && target?.id === appStore.state.user?.id)
      await appStore.refreshQuota();
  } catch (cause) {
    error.value = String(cause);
  } finally {
    busy.value = false;
  }
}
onMounted(() => run("load"));
defineExpose({
  busy,
  saveable: computed(() => canAssign.value && !!user.value),
  save: () => run("roles"),
});
</script>

<template>
  <section>
    <div class="actions">
      <AppSelect
        id="admin-credit-user"
        v-model="id"
        :options="options"
        :disabled="busy"
        aria-label="目标用户"
      />
      <AppButton type="button" :disabled="busy" @click="run('load')">刷新用户列表</AppButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <template v-if="user">
      <AppPanel :title="`#${id} ${user.display_name || user.login_id}`">
        <p id="admin-current-roles">当前角色：{{ user.roles.join("、") || "无" }}</p>
        <form v-if="canAssign" @submit.prevent="run('roles')">
          <AppFormField
            v-for="role in roles"
            :key="role"
            :id="'member-role-' + role"
            :label="role"
            checkbox
            ><input
              :id="'member-role-' + role"
              v-model="draft"
              type="checkbox"
              name="role"
              :value="role"
              :disabled="busy"
            ></AppFormField
          >
        </form>
        <AppButton
          v-if="canRead"
          id="admin-permissions-toggle"
          type="button"
          :aria-expanded="permissions"
          @click="permissions = !permissions"
          >最终权限</AppButton
        >
        <UserRecords
          v-if="canRead && permissions"
          kind="permissions"
          :id="id"
          :revision="recordsRevision + props.revision"
        />
      </AppPanel>
      <AppPanel v-if="appStore.can('admin.credits.adjust')" title="调整额度">
        <form @submit.prevent="run('credits')">
          <AppFormField id="admin-credit-bucket" label="额度类型"
            ><AppSelect
              id="admin-credit-bucket"
              v-model="bucket"
              aria-label="额度类型"
              :options="[
                { value: 'llm', label: 'LLM 额度' },
                { value: 'stt', label: 'STT 秒数' },
              ]"
            /></AppFormField
          >
          <AppFormField id="admin-credit-mode" label="操作方式"
            ><AppSelect
              id="admin-credit-mode"
              v-model="mode"
              aria-label="操作方式"
              :options="[
                { value: 'delta', label: '增减额度' },
                { value: 'balance', label: '设置余额' },
              ]"
            /></AppFormField
          >
          <AppFormField id="admin-credit-amount" label="数值" compact>
            <input
              id="admin-credit-amount"
              v-model.number="amount"
              type="number"
              required
              :min="mode === 'balance' ? 0 : undefined"
            ></AppFormField
          ><AppFormField id="admin-credit-reason" label="原因"
            ><input id="admin-credit-reason" v-model="reason" required></AppFormField
          >
          <AppButton type="submit" :busy="busy">应用额度变更</AppButton>
        </form>
      </AppPanel>
      <div v-if="appStore.can('admin.ledger.read')">
        <AppButton
          id="admin-ledger-toggle"
          type="button"
          :aria-expanded="ledger"
          @click="ledger = !ledger"
          >额度账本</AppButton
        >
        <UserRecords v-if="ledger" kind="ledger" :id="id" :revision="recordsRevision" />
      </div>
      <div class="list">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>登录方式</th>
              <th>登录标识</th>
              <th>显示名称</th>
              <th>角色</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" :data-user-id="u.id">
              <td>
                <AppButton
                  type="button"
                  :disabled="busy"
                  :aria-pressed="id === u.id"
                  @click="id = u.id"
                  >#{{ u.id }}</AppButton
                >
              </td>
              <td>{{ u.auth_mode }}</td>
              <td>{{ u.login_id }}</td>
              <td>{{ u.display_name }}</td>
              <td>{{ u.roles.join("、") || "无" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <p v-else-if="!busy && !error">暂无用户．</p>
  </section>
</template>

<style scoped>
section {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
}
form {
  margin-bottom: 10px;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 10px;
}
.list {
  overflow: auto;
}
section :deep(table) {
  width: 100%;
  border-collapse: collapse;
}
section :deep(:is(th, td)) {
  border-bottom: 1px solid var(--border);
  padding: 8px;
  text-align: left;
  min-width: 5rem;
  overflow-wrap: anywhere;
}
</style>
