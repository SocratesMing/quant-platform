<script setup lang="ts">
import type { StrategyVersionRead } from '@/types'
import { dateTimeShort } from '@/utils/format'

defineProps<{
  versions: StrategyVersionRead[]
  latestVersion: number
  dirty: boolean
  activeDiffVersion?: number | null
}>()

const emit = defineEmits<{
  diff: [versionNo: number]
  'diff-saved': []
  view: [versionNo: number]
  rollback: [versionNo: number]
}>()
</script>

<template>
  <div class="history-panel">
    <div class="head">
      <span class="title">版本历史</span>
      <span class="count mono">{{ versions.length }} 个版本</span>
    </div>

    <div v-if="dirty" class="working-tree">
      <div class="wt-row">
        <span class="wt-dot" />
        <span class="wt-title">当前工作区有未保存更改</span>
      </div>
      <el-button size="small" plain class="wt-btn" @click="emit('diff-saved')">
        <el-icon><Switch /></el-icon>对比已保存 v{{ latestVersion }}
      </el-button>
    </div>

    <div class="list">
      <div v-if="!versions.length" class="empty">暂无历史版本记录</div>
      <div
        v-for="ver in versions"
        :key="ver.version_no"
        class="ver-card"
        :class="{ active: activeDiffVersion === ver.version_no }"
      >
        <div class="ver-top">
          <span class="ver-no mono">v{{ ver.version_no }}</span>
          <el-tag
            v-if="ver.version_no === latestVersion"
            size="small"
            type="success"
            effect="plain"
          >
            当前
          </el-tag>
          <span class="ver-time mono">{{ dateTimeShort(ver.created_at) }}</span>
        </div>
        <div class="ver-note" :title="ver.note || '未填写版本说明'">
          {{ ver.note || '未填写版本说明' }}
        </div>
        <div class="ver-actions">
          <button
            type="button"
            class="act-link"
            title="与当前 strategy.py 进行并排 Diff 对比"
            @click="emit('diff', ver.version_no)"
          >
            对比当前
          </button>
          <button
            type="button"
            class="act-link"
            title="在只读标签页中查看该版本代码"
            @click="emit('view', ver.version_no)"
          >
            查看源码
          </button>
          <button
            v-if="ver.version_no !== latestVersion"
            type="button"
            class="act-link warn"
            title="回滚到此版本并生成新版本"
            @click="emit('rollback', ver.version_no)"
          >
            回滚
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.history-panel {
  display: flex;
  height: 100%;
  min-width: 0;
  flex-direction: column;
  background: var(--qp-panel-3);
}

.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px 6px;
}

.title {
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.count {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.working-tree {
  margin: 0 8px 8px;
  padding: 8px 10px;
  border: 1px solid color-mix(in srgb, var(--qp-warning) 35%, var(--qp-border));
  border-radius: var(--qp-radius-sm);
  background: color-mix(in srgb, var(--qp-warning) 8%, var(--qp-panel));
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wt-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--qp-text);
}

.wt-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qp-warning);
}

.wt-btn {
  width: 100%;
}

.list {
  flex: 1;
  overflow: auto;
  padding: 0 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.empty {
  padding: 20px 10px;
  color: var(--qp-muted-2);
  font-size: 12px;
  text-align: center;
}

.ver-card {
  padding: 8px 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: border-color var(--qp-duration-fast) var(--qp-ease-out);
}

.ver-card:hover {
  border-color: var(--qp-border-2);
}

.ver-card.active {
  border-color: var(--qp-accent);
  background: color-mix(in srgb, var(--qp-accent-bg) 55%, var(--qp-panel));
}

.ver-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ver-no {
  font-size: 12px;
  font-weight: 600;
  color: var(--qp-text);
}

.ver-time {
  margin-left: auto;
  font-size: 11px;
  color: var(--qp-muted-2);
}

.ver-note {
  overflow: hidden;
  color: var(--qp-muted);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ver-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-top: 2px;
}

.act-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--qp-accent-text);
  font-size: 11.5px;
  cursor: pointer;
}

.act-link:hover {
  text-decoration: underline;
}

.act-link.warn {
  margin-left: auto;
  color: var(--qp-warning);
}
</style>
