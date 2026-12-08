<script setup lang="ts">
import { computed } from 'vue'
import type { ProgressItem } from '@/stores/agent'

const props = defineProps<{
  progress: ProgressItem[]
  status: 'running' | 'done' | 'error'
}>()

const completed = computed(() => props.progress.filter((item) => !item.active).length)

function displayLabel(item: ProgressItem): string {
  const text = item.label.trim()
  if (!text) return item.kind === 'tool' ? '调用平台工具' : '执行分析'
  return text.replaceAll('_', ' ')
}
</script>

<template>
  <section v-if="progress.length" class="execution-timeline" aria-label="Agent 执行过程">
    <div class="timeline-head">
      <span>执行过程</span>
      <span>{{ completed }}/{{ progress.length }} 步</span>
    </div>
    <ol>
      <li
        v-for="(item, index) in progress"
        :key="`${item.kind}-${index}-${item.label}`"
        :class="{ active: item.active }"
      >
        <span class="rail" aria-hidden="true">
          <i />
        </span>
        <span class="step-content">
          <span class="step-main">
            <el-icon class="step-icon">
              <Loading v-if="item.active" />
              <Tools v-else-if="item.kind === 'tool'" />
              <CircleCheck v-else />
            </el-icon>
            <span>{{ displayLabel(item) }}</span>
            <small v-if="item.kind === 'tool'">工具</small>
          </span>
          <span v-if="item.detail" class="step-detail">{{ item.detail }}</span>
        </span>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.execution-timeline {
  padding: 10px 12px 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: color-mix(in srgb, var(--qp-panel-2) 60%, transparent);
}

.timeline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 7px;
  color: var(--qp-muted);
  font-size: 10.5px;
}

.timeline-head span:first-child {
  color: var(--qp-text-2);
  font-weight: 600;
}

ol {
  display: flex;
  margin: 0;
  padding: 0;
  flex-direction: column;
  list-style: none;
}

li {
  display: grid;
  grid-template-columns: 14px minmax(0, 1fr);
  min-height: 27px;
  gap: 7px;
  color: var(--qp-muted);
  font-size: 11.5px;
}

.rail {
  position: relative;
  display: flex;
  justify-content: center;
}

.rail::after {
  position: absolute;
  top: 10px;
  bottom: -1px;
  width: 1px;
  background: var(--qp-border);
  content: '';
}

li:last-child .rail::after {
  display: none;
}

.rail i {
  position: relative;
  z-index: 1;
  width: 6px;
  height: 6px;
  margin-top: 5px;
  border: 1px solid var(--qp-muted-2);
  border-radius: 50%;
  background: var(--qp-panel);
}

li.active .rail i {
  border-color: var(--qp-accent);
  background: var(--qp-accent);
  box-shadow: 0 0 0 3px var(--qp-accent-bg);
}

.step-content {
  display: flex;
  min-width: 0;
  padding: 1px 0 6px;
  flex-direction: column;
  gap: 2px;
}

.step-main {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 5px;
  color: var(--qp-text-2);
  line-height: 1.4;
}

.step-main > span:nth-child(2) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.step-icon {
  flex: 0 0 auto;
  color: var(--qp-muted-2);
  font-size: 11px;
}

li.active .step-icon {
  color: var(--qp-accent-text);
}

.step-main small {
  padding: 0 4px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  color: var(--qp-muted-2);
  font-size: 9px;
}

.step-detail {
  overflow: hidden;
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: 10px;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
