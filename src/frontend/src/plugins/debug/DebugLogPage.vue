<script setup lang="ts">
import { computed } from "vue";
import AppButton from "../../components/AppButton.vue";
import { appStore } from "../../stores/app";

interface SchedulerErrorRow {
  where: string;
  message: string;
}

const schedulerErrors = computed<SchedulerErrorRow[]>(() => {
  if (!appStore.can("scheduler.state.read")) return [];
  const rows: SchedulerErrorRow[] = [];
  for (const phase of appStore.state.schedulerState.phases) {
    const where = `${phase.scope.kind}:${phase.scope.id} / ${phase.phase}`;
    if (phase.meta.error) rows.push({ where: `${where}（阶段）`, message: phase.meta.error });
    if (phase.meta.initialization?.error) {
      rows.push({ where: `${where}（初始化）`, message: phase.meta.initialization.error });
    }
    for (const group of phase.groups) {
      for (const step of group.steps) {
        if (step.error) {
          rows.push({ where: `${where} / ${group.id} / ${step.id}`, message: step.error });
        }
      }
    }
  }
  return rows;
});

function timeLabel(time: number): string {
  return new Date(time).toLocaleString();
}
</script>

<template>
  <main v-if="appStore.can('account.login')" class="debug-page">
    <h1>错误日志</h1>
    <p class="hint">
      所有错误的详情只在这里显示．主界面只显示出错指示，远程视频无法解析时只显示固定提示句．
    </p>

    <section>
      <div class="section-head">
        <h2>前端错误（{{ appStore.state.debugErrors.length }}）</h2>
        <AppButton
          v-if="appStore.state.debugErrors.length"
          variant="secondary"
          type="button"
          @click="appStore.clearDebugErrors()"
          >清空</AppButton
        >
      </div>
      <article v-for="item in appStore.state.debugErrors" :key="item.id">
        <small>{{ timeLabel(item.time) }}</small>
        <pre>{{ item.message }}</pre>
      </article>
      <p v-if="!appStore.state.debugErrors.length">暂无前端错误．</p>
    </section>

    <section>
      <h2>任务错误（来自调度状态）</h2>
      <article v-for="(row, index) in schedulerErrors" :key="index">
        <small>{{ row.where }}</small>
        <pre>{{ row.message }}</pre>
      </article>
      <p v-if="!schedulerErrors.length">
        暂无任务错误．任务初始化或步骤失败时，详细错误预处理/步骤错误会汇聚显示在这里．
      </p>
    </section>
  </main>
</template>

<style scoped>
.debug-page {
  padding: 1rem;
  overflow: auto;
}
.hint {
  color: var(--muted);
}
.section-head {
  display: flex;
  align-items: center;
  gap: 12px;
}
section {
  margin-top: 1.5rem;
}
article {
  border-bottom: 1px solid var(--border, #ccc);
  padding: 0.75rem 0;
}
article small {
  color: var(--muted);
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
