<script setup lang="ts">
import AppFormField from "../../components/AppFormField.vue";
import { computed, onMounted, ref, shallowRef } from "vue";
import { requestJson } from "../../api/client";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import { appStore } from "../../stores/app";
import { type Matrix, type Policy, roleNames } from "./policy";

const emit = defineEmits<{ loaded: [policy: Policy]; saved: [] }>();
const writable = computed(() => appStore.can("admin.roles.write"));
const options = [
  { value: "allow", label: "允许" },
  { value: "deny", label: "禁止" },
  { value: "inherit", label: "不变" },
] as const;
const current = shallowRef<Policy>();
const draft = ref<Matrix>({});
const columns = computed(() => roleNames(draft.value));
const rows = computed(() =>
  [...(current.value?.permissions ?? [])].sort((a, b) =>
    a.name < b.name ? -1 : a.name > b.name ? 1 : 0,
  ),
);
const name = ref("");
const busy = ref(false);
const error = ref("");
const saved = ref(false);

function change(role: string, key: string, value: (typeof options)[number]["value"]) {
  const column = draft.value[role];
  if (column) column[key] = value;
  saved.value = false;
}
function add() {
  if (!writable.value || busy.value || !name.value) return;
  if (Object.hasOwn(draft.value, name.value)) {
    error.value = "角色名已存在．";
    return;
  }
  draft.value = {
    ...draft.value,
    [name.value]: Object.fromEntries(rows.value.map((row) => [row.name, "inherit" as const])),
  };
  name.value = error.value = "";
  saved.value = false;
}

async function sync(save: boolean) {
  if (busy.value || !appStore.can("admin.roles.read") || (save && !writable.value)) return;
  busy.value = true;
  saved.value = false;
  error.value = "";
  try {
    const data =
      save && current.value
        ? await requestJson<Policy>("PUT", "/api/admin/roles", {
            before: current.value.roles,
            roles: draft.value,
          })
        : await requestJson<Policy>("GET", "/api/admin/roles");
    current.value = data;
    draft.value = structuredClone(data.roles);
    emit("loaded", data);
    if (save) {
      saved.value = true;
      emit("saved");
    }
  } catch (cause) {
    error.value = String(cause);
  } finally {
    busy.value = false;
  }
}
onMounted(() => sync(false));
defineExpose({
  busy,
  saveable: computed(() => writable.value && !!current.value),
  save: () => sync(true),
});
</script>

<template>
  <section>
    <form v-if="writable && current" @submit.prevent="add">
      <AppFormField id="admin-role-name" label="角色名"
        ><input id="admin-role-name" v-model.trim="name" required :disabled="busy"></AppFormField
      >
      <AppButton id="admin-role-add" type="submit" :disabled="busy">新增角色</AppButton>
    </form>
    <AppButton type="button" :disabled="busy" @click="sync(false)">重新加载并放弃草稿</AppButton>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="saved" role="status">角色权限已保存．</p>
    <div v-if="current" class="matrix">
      <table id="admin-matrix">
        <thead>
          <tr>
            <th scope="col">权限</th>
            <th v-for="role in columns" :key="role" scope="col">{{ role }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.name" :data-permission="row.name">
            <th scope="row">{{ row.label }}<br><code>{{ row.name }}</code></th>
            <td
              v-for="role in columns"
              :key="role"
              :data-role="role"
              :data-decision="draft[role]?.[row.name]"
            >
              <AppSelect
                v-if="writable"
                :options="options"
                :disabled="busy"
                :aria-label="`${row.label} ${row.name} ${role}`"
                :model-value="draft[role]?.[row.name] ?? 'inherit'"
                @update:model-value="change(role, row.name, $event)"
              />
              <template v-else>{{
                options.find((o) => o.value === draft[role]?.[row.name])?.label
              }}</template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
form {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}
form .app-form-field {
  flex: 1 1 12rem;
  margin: 0;
}
form {
  align-items: end;
}
.matrix {
  overflow: auto;
  max-height: 60vh;
  margin-top: 12px;
}
table {
  border-spacing: 0;
  width: 100%;
}
th,
td {
  padding: 8px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  min-width: 8rem;
  overflow-wrap: anywhere;
}
th {
  position: sticky;
  background: var(--surface);
  z-index: 1;
}
thead th {
  top: 0;
  z-index: 2;
}
th:first-child {
  left: 0;
  min-width: min(42vw, 18rem);
}
thead th:first-child {
  z-index: 3;
}
code {
  font-weight: 400;
  color: var(--muted);
}
</style>
