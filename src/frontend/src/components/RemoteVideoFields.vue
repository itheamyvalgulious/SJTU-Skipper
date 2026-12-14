<script setup lang="ts">
import { useId } from "vue";
import AppFormField from "./AppFormField.vue";
import AppSelect from "./AppSelect.vue";
import { appStore } from "../stores/app";
const id = useId();
defineProps<{ busy: boolean; requiredTitle?: boolean }>();
const source = defineModel<string>("source", { required: true });
const title = defineModel<string>("title", { required: true });
const kind = defineModel<"recording" | "live">("kind", { required: true });
const autoNote = defineModel<boolean>("autoNote", { required: true });
</script>
<template>
  <div>
    <AppFormField :id="id + '-source'" label="远程视频 URL"
      ><input
        :id="id + '-source'"
        v-model="source"
        type="url"
        required
        placeholder="https://example.com/lecture.mp4"
        :disabled="busy"
      ></AppFormField
    >
    <AppFormField :id="id + '-title'" :label="requiredTitle ? '标题' : '课程名称（可选）'"
      ><input
        :id="id + '-title'"
        v-model="title"
        type="text"
        :required="requiredTitle"
        :disabled="busy"
      ></AppFormField
    >
    <AppFormField :id="id + '-kind'" label="来源类型"
      ><AppSelect
        :id="id + '-kind'"
        v-model="kind"
        :disabled="busy"
        :options="[
          { value: 'recording', label: '录播' },
          { value: 'live', label: '直播' },
        ]"
        aria-label="来源类型"
      /></AppFormField
    >
    <AppFormField
      v-if="appStore.can('notes.generate')"
      :id="id + '-auto'"
      checkbox
      label="自动生成笔记"
      ><input :id="id + '-auto'" v-model="autoNote" type="checkbox" :disabled="busy"></AppFormField
    >
  </div>
</template>
