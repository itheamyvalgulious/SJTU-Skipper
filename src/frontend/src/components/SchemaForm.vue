<script setup lang="ts" generic="Value extends object | JsonPrimitive | undefined">
import { ArrowDown, ArrowUp, Plus, Trash2, Undo2 } from "@lucide/vue";
import { computed, ref, useId } from "vue";
import type { JsonPrimitive, JsonSchema } from "../api/schemas";
import AppButton from "./AppButton.vue";
import AppFormField from "./AppFormField.vue";
import AppSelect from "./AppSelect.vue";
import {
  resolveSchema,
  type SchemaObject,
  type SchemaValue,
  schemaDefault,
  schemaMatches,
  schemaType,
} from "./schemaForm";

defineOptions({ name: "SchemaForm" });
const props = withDefaults(
  defineProps<{
    schema: JsonSchema;
    rootSchema?: JsonSchema;
    modelValue: Value;
    label?: string;
    labels?: Record<string, string> | undefined;
    path?: string;
    required?: boolean;
    disabled?: boolean;
  }>(),
  { path: "", required: true, disabled: false },
);
const emit = defineEmits<{ "update:modelValue": [value: Value] }>();
const value = computed(() => props.modelValue as SchemaValue);
const id = useId();
const fieldId = `schema-${id}`;
const root = computed(() => props.rootSchema ?? props.schema);
const resolved = computed(() => resolveSchema(props.schema, root.value));
const variants = computed(() => resolved.value.anyOf ?? resolved.value.oneOf ?? []);
const selectedVariant = ref<number>();
const branch = computed(
  () =>
    selectedVariant.value ??
    Math.max(
      0,
      variants.value.findIndex((schema) => schemaMatches(schema, value.value, root.value)),
    ),
);
const effective = computed(() => {
  const variant = variants.value[branch.value];
  if (!variant) return resolved.value;
  const { anyOf: _anyOf, oneOf: _oneOf, ...base } = resolved.value;
  return { ...base, ...resolveSchema(variant, root.value) };
});
const unconstrained = computed(
  () =>
    !effective.value.type &&
    !effective.value.properties &&
    !effective.value.items &&
    !effective.value.enum &&
    effective.value.const === undefined &&
    effective.value.additionalProperties === undefined,
);
const typeOverride = ref<string>();
const type = computed(() => typeOverride.value ?? schemaType(effective.value, value.value));
const nullable = computed(
  () =>
    effective.value.nullable ||
    effective.value.type === "null" ||
    (Array.isArray(effective.value.type) && effective.value.type.includes("null")),
);
const isNull = computed(() => props.modelValue === null);
const presenceOverride = ref<boolean>();
const present = computed(() => presenceOverride.value ?? props.modelValue !== undefined);
const title = computed(
  () => props.label ?? effective.value.title ?? props.path.split(".").at(-1) ?? "",
);
const objectValue = computed<SchemaObject>(() =>
  typeof value.value === "object" && value.value !== null && !Array.isArray(value.value)
    ? value.value
    : {},
);
const arrayValue = computed<SchemaValue[]>(() => (Array.isArray(value.value) ? value.value : []));
const properties = computed(() => effective.value.properties ?? {});
const extraKeys = computed(() =>
  Object.keys(objectValue.value).filter((key) => !(key in properties.value)),
);
const additional = computed<JsonSchema>(() =>
  typeof effective.value.additionalProperties === "object"
    ? effective.value.additionalProperties
    : {},
);
const acceptsAdditional = computed(() => effective.value.additionalProperties !== false);
const newKey = ref("");
const keyError = ref("");
const savedValue = ref<SchemaValue>();
const enumOptions = computed(() =>
  (
    effective.value.enum ?? (effective.value.const !== undefined ? [effective.value.const] : [])
  ).map((value) => ({ value, label: value === null ? "空值" : String(value) })),
);
const scalarValue = computed<JsonPrimitive>(() =>
  typeof value.value === "string" ||
  typeof value.value === "number" ||
  typeof value.value === "boolean" ||
  value.value === null
    ? value.value
    : "",
);
const typeOptions = [
  { value: "string", label: "文本" },
  { value: "number", label: "数值" },
  { value: "boolean", label: "布尔值" },
  { value: "object", label: "对象" },
  { value: "array", label: "列表" },
  { value: "null", label: "空值" },
];
const variantOptions = computed(() =>
  variants.value.map((schema, index) => {
    const value = resolveSchema(schema, root.value);
    const discriminator = Object.entries(value.properties ?? {}).find(
      ([, child]) => child.const !== undefined || child.enum?.length === 1,
    );
    const detail = discriminator
      ? `（${String(discriminator[1].const ?? discriminator[1].enum?.[0])}）`
      : "";
    const type = schemaType(value);
    const label = value.title ?? typeOptions.find((option) => option.value === type)?.label ?? type;
    return { value: index, label: `${index + 1}：${label}${detail}` };
  }),
);
function update(value: SchemaValue): void {
  emit("update:modelValue", value as Value);
}
function childPath(key: string): string {
  return props.path ? `${props.path}.${key}` : key;
}
function childLabel(key: string, schema: JsonSchema): string {
  return props.labels?.[childPath(key)] ?? props.labels?.[key] ?? schema.title ?? key;
}
function setProperty(key: string, value: SchemaValue): void {
  const result = { ...objectValue.value };
  if (value === undefined) delete result[key];
  else result[key] = value;
  update(result);
}
function addProperty(): void {
  const key = newKey.value.trim();
  if (!key) {
    keyError.value = "参数名不能为空．";
    return;
  }
  if (key in objectValue.value || key in properties.value) {
    keyError.value = "参数名已存在．";
    return;
  }
  setProperty(key, schemaDefault(additional.value, root.value));
  newKey.value = "";
  keyError.value = "";
}
function setItem(index: number, value: SchemaValue): void {
  const result = arrayValue.value.slice();
  result[index] = value;
  update(result);
}
function removeItem(index: number): void {
  update(arrayValue.value.filter((_, i) => i !== index));
}
function moveItem(index: number, offset: number): void {
  const result = arrayValue.value.slice();
  [result[index], result[index + offset]] = [result[index + offset], result[index]];
  update(result);
}
function togglePresent(): void {
  if (present.value) {
    savedValue.value = value.value;
    presenceOverride.value = false;
    update(undefined);
  } else {
    presenceOverride.value = true;
    update(
      savedValue.value !== undefined
        ? savedValue.value
        : schemaDefault(effective.value, root.value),
    );
  }
}
function changeVariant(index: number): void {
  selectedVariant.value = index;
  typeOverride.value = undefined;
  const variant = variants.value[index];
  if (variant) {
    const next = resolveSchema(variant, root.value);
    if (
      schemaType(next) === "object" &&
      typeof value.value === "object" &&
      value.value !== null &&
      !Array.isArray(value.value)
    ) {
      const result = { ...value.value };
      for (const [key, child] of Object.entries(next.properties ?? {})) {
        if (
          child.const !== undefined ||
          child.enum?.length === 1 ||
          (next.required?.includes(key) && !schemaMatches(child, result[key], root.value))
        )
          result[key] = schemaDefault(child, root.value);
      }
      update(result);
    } else if (!schemaMatches(variant, value.value, root.value))
      update(schemaDefault(variant, root.value));
  }
}
function changeType(value: string): void {
  typeOverride.value = value;
  update(schemaDefault({ type: value }, root.value));
}
function toggleNull(): void {
  if (isNull.value)
    update(
      savedValue.value ??
        schemaDefault(
          {
            ...effective.value,
            nullable: false,
            type: Array.isArray(effective.value.type)
              ? effective.value.type.filter((value) => value !== "null")
              : effective.value.type === "null"
                ? "string"
                : effective.value.type,
          },
          root.value,
        ),
    );
  else {
    savedValue.value = value.value;
    update(null);
  }
}
function inputNumber(event: Event): void {
  const input = event.target as HTMLInputElement;
  if (Number.isFinite(input.valueAsNumber)) update(input.valueAsNumber);
  else if (!input.value) {
    presenceOverride.value = true;
    update(undefined);
  }
}
</script>

<template>
  <div
    class="schema-field"
    :data-schema-path="path"
    :data-schema-type="type"
    :data-schema-present="present"
  >
    <div v-if="!required" class="presence-row">
      <span>{{ title }}</span>
      <AppButton
        :icon="present ? Undo2 : Plus"
        variant="text"
        :disabled="disabled"
        data-schema-action="presence"
        @click="togglePresent"
        >{{
          present ? "恢复默认" : "设置"
        }}</AppButton
      >
    </div>
    <template v-if="present || required">
      <AppFormField v-if="variants.length > 1" :id="`${fieldId}-variant`" :label="`${title}类型`">
        <AppSelect
          :id="`${fieldId}-variant`"
          :model-value="branch"
          :options="variantOptions"
          :disabled="disabled"
          data-schema-action="variant"
          @update:model-value="changeVariant"
        />
      </AppFormField>
      <AppFormField v-if="unconstrained" :id="`${fieldId}-type`" :label="`${title}值类型`">
        <AppSelect
          :id="`${fieldId}-type`"
          :model-value="type"
          :options="typeOptions"
          :disabled="disabled"
          data-schema-action="type"
          @update:model-value="changeType"
        />
      </AppFormField>
      <AppFormField
        v-if="nullable && effective.type !== 'null'"
        :id="`${fieldId}-null`"
        label="使用空值"
        checkbox
        ><input
          :id="`${fieldId}-null`"
          type="checkbox"
          :checked="isNull"
          :disabled="disabled"
          data-schema-action="null"
          @change="toggleNull"
        ></AppFormField
      >
      <p v-if="(isNull && nullable) || type === 'null'" class="null-value">{{ title }}：null</p>
      <AppFormField v-else-if="enumOptions.length" :id="fieldId" :label="title">
        <AppSelect
          :id="fieldId"
          :model-value="scalarValue"
          :options="enumOptions"
          :disabled="disabled || effective.const !== undefined"
          data-schema-input
          @update:model-value="update"
        />
      </AppFormField>
      <fieldset v-else-if="type === 'object'" :disabled="disabled" class="schema-group">
        <legend v-if="title">{{ title }}</legend>
        <SchemaForm
          v-for="(schema, key) in properties"
          :key="key"
          :schema="schema"
          :root-schema="root"
          :model-value="objectValue[key]"
          :labels="labels"
          :label="childLabel(String(key), schema)"
          :path="childPath(String(key))"
          :required="effective.required?.includes(String(key)) ?? false"
          :disabled="disabled"
          @update:model-value="setProperty(String(key), $event)"
        />
        <div v-for="key in extraKeys" :key="key" class="extra-property" :data-schema-key="key">
          <SchemaForm
            :schema="additional"
            :root-schema="root"
            :model-value="objectValue[key]"
            :labels="labels"
            :label="childLabel(key, additional)"
            :path="childPath(key)"
            :disabled="disabled"
            @update:model-value="setProperty(key, $event)"
          />
          <AppButton
            :icon="Trash2"
            variant="text"
            :disabled="disabled"
            data-schema-action="remove-property"
            @click="setProperty(key, undefined)"
            >删除参数</AppButton
          >
        </div>
        <div v-if="acceptsAdditional" class="add-property">
          <AppFormField :id="`${fieldId}-key`" label="参数名"
            ><input
              :id="`${fieldId}-key`"
              v-model="newKey"
              :disabled="disabled"
              data-schema-action="new-key"
              @keydown.enter.prevent="addProperty"
            ></AppFormField
          >
          <AppButton
            :icon="Plus"
            :disabled="disabled"
            data-schema-action="add-property"
            @click="addProperty"
            >添加参数</AppButton
          >
          <p v-if="keyError" role="alert">{{ keyError }}</p>
        </div>
      </fieldset>
      <fieldset v-else-if="type === 'array'" :disabled="disabled" class="schema-group">
        <legend>{{ title }}</legend>
        <div
          v-for="(item, index) in arrayValue"
          :key="index"
          class="array-item"
          :data-schema-index="index"
        >
          <SchemaForm
            :schema="effective.items ?? {}"
            :root-schema="root"
            :model-value="item"
            :labels="labels"
            :label="`${title} ${index + 1}`"
            :path="childPath(String(index))"
            :disabled="disabled"
            @update:model-value="setItem(index, $event)"
          />
          <div class="item-actions">
            <AppButton
              :icon="ArrowUp"
              icon-only
              aria-label="上移"
              :disabled="disabled || index === 0"
              data-schema-action="move-up"
              @click="moveItem(index, -1)"
            />
            <AppButton
              :icon="ArrowDown"
              icon-only
              aria-label="下移"
              :disabled="disabled || index === arrayValue.length - 1"
              data-schema-action="move-down"
              @click="moveItem(index, 1)"
            />
            <AppButton
              :icon="Trash2"
              variant="text"
              :disabled="disabled || arrayValue.length <= (effective.minItems ?? 0)"
              data-schema-action="remove-item"
              @click="removeItem(index)"
              >删除项目</AppButton
            >
          </div>
        </div>
        <AppButton
          :icon="Plus"
          :disabled="
            disabled ||
            (effective.maxItems !== undefined && arrayValue.length >= effective.maxItems)
          "
          data-schema-action="add-item"
          @click="update([...arrayValue, schemaDefault(effective.items ?? {}, root)])"
          >添加项目</AppButton
        >
      </fieldset>
      <AppFormField v-else-if="type === 'boolean'" :id="fieldId" :label="title" checkbox
        ><input
          :id="fieldId"
          type="checkbox"
          :checked="Boolean(modelValue)"
          :disabled="disabled"
          data-schema-input
          @change="update(($event.target as HTMLInputElement).checked)"
        ></AppFormField
      >
      <AppFormField
        v-else-if="type === 'number' || type === 'integer'"
        :id="fieldId"
        :label="title"
        compact
        ><input
          :id="fieldId"
          type="number"
          :value="modelValue"
          :min="effective.minimum"
          :max="effective.maximum"
          :step="effective.multipleOf ?? (type === 'integer' ? 1 : 'any')"
          :required="required"
          :disabled="disabled"
          data-schema-input
          @input="inputNumber"
        ></AppFormField
      >
      <AppFormField v-else :id="fieldId" :label="title"
        ><input
          :id="fieldId"
          :type="path.endsWith('apiKey') ? 'password' : 'text'"
          :value="modelValue ?? ''"
          :minlength="effective.minLength"
          :maxlength="effective.maxLength"
          :pattern="effective.pattern"
          :required="required"
          :disabled="disabled"
          :autocomplete="path.endsWith('apiKey') ? 'off' : undefined"
          data-schema-input
          @input="update(($event.target as HTMLInputElement).value)"
        ></AppFormField
      >
    </template>
  </div>
</template>

<style scoped>
.schema-field {
  min-width: 0;
  width: 100%;
  max-width: 42rem;
  text-align: left;
}
.presence-row,
.item-actions {
  display: flex;
  justify-content: flex-start;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.presence-row {
  min-height: 38px;
}
.presence-row > span {
  font-weight: 500;
}
.schema-group {
  min-width: 0;
  margin: 12px 0;
  padding: 12px 16px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
}
.schema-group legend {
  padding-inline: 6px;
  font-weight: 500;
}
.array-item,
.extra-property {
  margin-block: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-subtle);
}
.add-property {
  max-width: 28rem;
}
.null-value {
  color: var(--muted);
}
[role="alert"] {
  color: var(--error);
}
</style>
