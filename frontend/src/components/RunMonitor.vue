<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    running?: boolean
    elapsedMs?: number
    logs?: string[]
    error?: string
    title?: string
  }>(),
  { running: false, elapsedMs: 0, logs: () => [], error: '', title: '运行监控' },
)

const status = computed(() => {
  if (props.error) return { type: 'danger', text: '失败' }
  if (props.running) return { type: 'warning', text: '运行中' }
  if (props.logs.length) return { type: 'success', text: '完成' }
  return { type: 'info', text: '待运行' }
})
</script>

<template>
  <div class="run-monitor">
    <div class="head">
      <span class="title">{{ title }}</span>
      <el-tag :type="status.type as 'success' | 'warning' | 'danger' | 'info'" size="small" effect="dark">
        {{ status.text }}
      </el-tag>
      <span class="elapsed">{{ elapsedMs ? `${elapsedMs.toFixed(1)} ms` : '' }}</span>
    </div>
    <el-progress v-if="running" :percentage="100" :indeterminate="true" :duration="2" :show-text="false" />
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="alert" />
    <div class="logs">
      <el-empty v-if="!logs.length && !running" description="暂无日志" :image-size="48" />
      <div v-for="(line, index) in logs" :key="index" class="line">
        <span class="index">{{ String(index + 1).padStart(2, '0') }}</span>
        <span>{{ line }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.run-monitor {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.title {
  font-size: 13px;
  color: var(--qp-text-2);
  font-weight: 600;
}

.elapsed {
  margin-left: auto;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.alert {
  margin-bottom: 4px;
}

.logs {
  max-height: 220px;
  overflow: auto;
  font-family: var(--qp-font-mono);
  font-size: 12px;
  background: var(--qp-panel-3);
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  padding: 8px 10px;
}

.line {
  display: flex;
  gap: 10px;
  color: var(--qp-muted);
  padding: 2px 0;
}

.index {
  color: var(--qp-muted-2);
}
</style>
