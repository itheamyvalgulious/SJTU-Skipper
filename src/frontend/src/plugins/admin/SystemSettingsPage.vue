<script setup lang="ts">
import { computed, ref } from "vue";
import SettingsLayout from "../../components/SettingsLayout.vue";
import { appStore } from "../../stores/app";
import AdminSettings from "./AdminSettings.vue";
import AdminUsers from "./AdminUsers.vue";
import { type Policy, roleNames } from "./policy";
import RoleMatrix from "./RoleMatrix.vue";
import TelemetrySettings from "./TelemetrySettings.vue";

const groups = ref<string[]>([]);
const categories = computed(() => [
  ...groups.value.map((title) => ({ id: `group:${title}`, title })),
  ...(appStore.state.plugins.includes("telemetry") && appStore.can("admin.settings.read")
    ? [{ id: "telemetry", title: "遥测" }]
    : []),
  ...(appStore.can("admin.users.read") ? [{ id: "users", title: "用户管理" }] : []),
  ...(appStore.can("admin.roles.read") ? [{ id: "roles", title: "角色权限" }] : []),
]);
const policy = ref<Policy>();
const roles = computed(() => (policy.value ? roleNames(policy.value.roles) : []));
const revision = ref(0);
</script>
<template>
  <main class="system-settings-page">
    <h1>系统设置</h1>
    <SettingsLayout :categories="categories" v-slot="{ active }">
      <AdminSettings
        v-if="appStore.can('admin.settings.read') || appStore.can('admin.llm.read')"
        :active="active"
        @groups="groups = $event"
      />
      <TelemetrySettings v-if="active === 'telemetry'" />
      <AdminUsers v-if="active === 'users'" :roles="roles" :revision="revision" />
      <RoleMatrix
        v-if="appStore.can('admin.roles.read')"
        v-show="active === 'roles'"
        @loaded="policy = $event"
        @saved="++revision"
      />
      <p v-if="!active && !appStore.can('admin.settings.read') && !appStore.can('admin.llm.read')">
        没有可查看的管理分区．
      </p>
    </SettingsLayout>
  </main>
</template>
<style scoped>
.system-settings-page {
  padding: 1.25rem;
  min-width: 0;
  overflow: auto;
  height: 100%;
  box-sizing: border-box;
}
h1 {
  margin: 0;
  font-size: 1.35rem;
}
</style>
