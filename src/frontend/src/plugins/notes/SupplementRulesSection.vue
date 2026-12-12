<script setup lang="ts">
import { Plus, RefreshCw, Save, Trash2 } from "@lucide/vue";
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import type { JsonValue, SettingsResponse } from "../../api/schemas";
import AppButton from "../../components/AppButton.vue";
import AppFormField from "../../components/AppFormField.vue";
import AppPanel from "../../components/AppPanel.vue";
import AppSelect from "../../components/AppSelect.vue";

interface SupplementRule {
  name: string;
  type: "fill" | "extra";
  condition: string;
  content: string;
  enabled: boolean;
}

const typeOptions: readonly { value: "fill" | "extra"; label: string }[] = [
  { value: "fill", label: "fill（补全缺失步骤/前置）" },
  { value: "extra", label: "extra（课外延伸补充）" },
];

const rules = ref<SupplementRule[]>([]);
const ready = ref(false);
const busy = ref(false);
const error = ref("");
const message = ref("");

function normalizeRules(raw: JsonValue | undefined): SupplementRule[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((item): item is Record<string, JsonValue> => Boolean(item && typeof item === "object" && !Array.isArray(item)))
    .map((item) => ({
      name: typeof item.name === "string" ? item.name : "",
      type: item.type === "extra" ? "extra" : "fill",
      condition: typeof item.condition === "string" ? item.condition : "",
      content: typeof item.content === "string" ? item.content : "",
      enabled: item.enabled !== false,
    }));
}

async function load(): Promise<void> {
  busy.value = true;
  error.value = "";
  message.value = "";
  try {
    const response = await requestJson<SettingsResponse>("GET", "/api/settings");
    const item = response.groups
      .flatMap((group) => group.items)
      .find((entry) => entry.key === "notes.supplement_rules");
    const raw = response.values["notes.supplement_rules"] ?? item?.default ?? [];
    rules.value = normalizeRules(raw);
    ready.value = true;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

function addRule(): void {
  error.value = "";
  message.value = "";
  rules.value.push({
    name: "",
    type: "extra",
    condition: "",
    content: "",
    enabled: true,
  });
}

function removeRule(index: number): void {
  error.value = "";
  message.value = "";
  rules.value.splice(index, 1);
}

async function save(): Promise<void> {
  error.value = "";
  message.value = "";
  const cleaned: SupplementRule[] = [];
  for (const [i, rule] of rules.value.entries()) {
    const name = rule.name.trim();
    if (!name) {
      error.value = `第 ${i + 1} 条规则的名称不能为空．`;
      return;
    }
    cleaned.push({
      name,
      type: rule.type === "extra" ? "extra" : "fill",
      condition: rule.condition.trim(),
      content: rule.content.trim(),
      enabled: Boolean(rule.enabled),
    });
  }
  busy.value = true;
  try {
    const response = await requestJson<SettingsResponse>("PUT", "/api/settings", {
      values: { "notes.supplement_rules": cleaned as unknown as JsonValue },
    });
    rules.value = normalizeRules(
      response.values["notes.supplement_rules"] ?? (cleaned as unknown as JsonValue),
    );
    message.value = "已保存补充规则．";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}

onMounted(() => {
  void load();
});
</script>

<template>
  <section class="supplement-rules" data-supplement-rules>
    <header class="section-heading">
      <div>
        <h2>主动补充规则</h2>
        <p class="subtitle">
          笔记初稿完成后，并行评估步骤会将已启用的规则拼装进提示词，触发命中的规则交由子代理写入正文．
        </p>
      </div>
      <div class="header-actions">
        <AppButton
          :icon="RefreshCw"
          icon-only
          aria-label="刷新规则"
          title="刷新规则"
          :disabled="busy"
          @click="load"
        />
        <AppButton :icon="Plus" :disabled="busy" @click="addRule">添加规则</AppButton>
        <AppButton :icon="Save" variant="primary" :disabled="busy || !ready" @click="save"
          >保存规则</AppButton
        >
      </div>
    </header>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="message" class="status" role="status">{{ message }}</p>

    <div v-if="ready" class="rules-list">
      <p v-if="!rules.length" class="empty">
        暂无补充规则．点击右上角「添加规则」新增，或保存空列表以跳过主动补充．
      </p>

      <AppPanel
        v-for="(rule, index) in rules"
        :key="index"
        :title="rule.name.trim() || `规则 #${index + 1}`"
        class="rule-card"
      >
        <template #actions>
          <label class="toggle-label">
            <input v-model="rule.enabled" type="checkbox" :disabled="busy" />
            <span>启用</span>
          </label>
          <AppButton
            :icon="Trash2"
            variant="danger"
            :disabled="busy"
            @click="removeRule(index)"
            >删除</AppButton
          >
        </template>

        <div class="rule-grid">
          <AppFormField :id="`rule-name-${index}`" label="规则名称 (name)">
            <input
              :id="`rule-name-${index}`"
              v-model="rule.name"
              type="text"
              placeholder="例如：反例 / 直观解释 / 推导跳步补齐"
              :disabled="busy"
            />
          </AppFormField>

          <AppFormField :id="`rule-type-${index}`" label="补充类型 (type)">
            <AppSelect
              :id="`rule-type-${index}`"
              v-model="rule.type"
              :options="typeOptions"
              :disabled="busy"
            />
          </AppFormField>
        </div>

        <AppFormField :id="`rule-condition-${index}`" label="触发条件 (condition)">
          <textarea
            :id="`rule-condition-${index}`"
            v-model="rule.condition"
            rows="2"
            placeholder="满足什么条件时触发该补充（例如：定理包含易忽略前提，且前后文未给出反例）"
            :disabled="busy"
          />
        </AppFormField>

        <AppFormField :id="`rule-content-${index}`" label="补充内容要求 (content)">
          <textarea
            :id="`rule-content-${index}`"
            v-model="rule.content"
            rows="2"
            placeholder="命中后应补充什么内容（例如：构造去掉该前提后结论失效的具体反例并说明原因）"
            :disabled="busy"
          />
        </AppFormField>
      </AppPanel>
    </div>
  </section>
</template>

<style scoped>
.supplement-rules {
  width: 100%;
  max-width: 56rem;
  color: var(--fg);
  text-align: left;
}
.section-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.section-heading h2 {
  margin: 0 0 4px;
}
.subtitle,
.empty {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
}
.header-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.rules-list {
  display: grid;
  gap: 16px;
}
.rule-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
}
.toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  cursor: pointer;
}
input[type="text"],
textarea {
  width: 100%;
  padding: 0.5rem;
}
textarea {
  resize: vertical;
}
.error {
  color: var(--error);
}
.status {
  color: var(--accent);
}
@media (max-width: 640px) {
  .rule-grid {
    grid-template-columns: 1fr;
  }
}
</style>
