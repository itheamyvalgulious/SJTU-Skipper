<script setup lang="ts">
import { computed, ref } from "vue";
import SettingsLayout from "../../components/SettingsLayout.vue";
import { appStore } from "../../stores/app";
import AdminSettings from "./AdminSettings.vue";
import AdminUsers from "./AdminUsers.vue";
import { type Policy, roleNames } from "./policy";
import RoleMatrix from "./RoleMatrix.vue";
import TelemetrySettings from "./TelemetrySettings.vue";

const editor = ref<InstanceType<typeof AdminSettings>>();
const category = ref("");
const matrix = ref<InstanceType<typeof RoleMatrix>>();
const users = ref<InstanceType<typeof AdminUsers>>();
const telemetry = ref<InstanceType<typeof TelemetrySettings>>();
const activeEditor = computed(() => {
  switch (
    categories.value.find((item) => item.id === category.value)?.id ??
    categories.value[0]?.id
  ) {
    case "roles":
      return matrix.value;
    case "users":
      return users.value;
    case "telemetry":
      return telemetry.value;
    default:
      return editor.value;
  }
});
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
  <SettingsLayout
    title="系统设置"
    v-model="category"
    :busy="!!activeEditor?.busy"
    :saveable="!!activeEditor?.saveable"
    @save="activeEditor?.save()"
    :categories="categories"
    v-slot="{ active }"
  >
    <AdminSettings
      ref="editor"
      v-if="appStore.can('admin.settings.read') || appStore.can('admin.llm.read')"
      :active="active"
      @groups="groups = $event"
    />
    <TelemetrySettings ref="telemetry" v-if="active === 'telemetry'" />
    <AdminUsers ref="users" v-if="active === 'users'" :roles="roles" :revision="revision" />
    <RoleMatrix
      ref="matrix"
      v-if="appStore.can('admin.roles.read')"
      v-show="active === 'roles'"
      @loaded="policy = $event"
      @saved="++revision"
    />
    <p v-if="!active && !appStore.can('admin.settings.read') && !appStore.can('admin.llm.read')">
      没有可查看的管理分区．
    </p>
  </SettingsLayout>
</template>
