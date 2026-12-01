<script setup lang="ts">
import type { CursorState } from '@/components/StrategyCodeEditor.vue'

defineProps<{
  versionNo: number
  dirty: boolean
  errorCount: number
  warningCount: number
  analyzing: boolean
  running: boolean
  marketMeta: string
  cursor: CursorState
  languageLabel: string
  wordWrap: 'on' | 'off'
  minimap: boolean
  defaultEditorLabel: string
}>()

const emit = defineEmits<{
  'open-problems': []
  'goto-line': []
  'toggle-wrap': []
  'toggle-minimap': []
  'open-external': []
}>()
</script>

<template>
  <footer class="ide-statusbar" role="status" aria-label="编辑器状态栏">
    <div class="sb-left">
      <span class="sb-item sb-branch mono" :class="{ dirty }" title="当前策略版本">
        <el-icon :size="12"><CollectionTag /></el-icon>
        <span>v{{ versionNo }}{{ dirty ? '*' : '' }}</span>
      </span>

      <button
        type="button"
        class="sb-item clickable"
        :class="{ 'has-err': errorCount > 0, 'has-warn': errorCount === 0 && warningCount > 0 }"
        title="点击查看问题面板"
        @click="emit('open-problems')"
      >
        <span class="diag-pair">
          <el-icon :size="12"><CircleClose /></el-icon>
          <span class="mono">{{ errorCount }}</span>
        </span>
        <span class="diag-pair">
          <el-icon :size="12"><Warning /></el-icon>
          <span class="mono">{{ warningCount }}</span>
        </span>
      </button>

      <span v-if="running" class="sb-item live">
        <el-icon class="is-loading" :size="12"><Loading /></el-icon>
        <span>调试运行中…</span>
      </span>
      <span v-else-if="analyzing" class="sb-item">
        <el-icon class="is-loading" :size="12"><Loading /></el-icon>
        <span>静态分析中…</span>
      </span>

      <span v-if="marketMeta" class="sb-item muted mono hide-sm">{{ marketMeta }}</span>
    </div>

    <div class="sb-right">
      <button
        type="button"
        class="sb-item clickable mono"
        title="跳转到指定行（Ctrl+G）"
        @click="emit('goto-line')"
      >
        行 {{ cursor.line }}, 列 {{ cursor.column }}
        <template v-if="cursor.selectionLength > 0">（已选 {{ cursor.selectionLength }}）</template>
      </button>

      <span class="sb-item mono hide-md">空格: 4</span>
      <span class="sb-item mono hide-md">UTF-8</span>
      <span class="sb-item mono">{{ languageLabel }}</span>

      <button
        type="button"
        class="sb-item clickable hide-sm"
        :class="{ active: wordWrap === 'on' }"
        title="切换自动换行"
        @click="emit('toggle-wrap')"
      >
        {{ wordWrap === 'on' ? '换行:开' : '换行:关' }}
      </button>

      <button
        type="button"
        class="sb-item clickable hide-sm"
        :class="{ active: minimap }"
        title="切换缩略图"
        @click="emit('toggle-minimap')"
      >
        {{ minimap ? '缩略图:开' : '缩略图:关' }}
      </button>

      <button
        type="button"
        class="sb-item clickable external"
        :title="`使用 ${defaultEditorLabel} 打开策略目录`"
        @click="emit('open-external')"
      >
        <el-icon :size="12"><FolderOpened /></el-icon>
        <span>{{ defaultEditorLabel }}</span>
      </button>
    </div>
  </footer>
</template>

<style scoped>
.ide-statusbar {
  display: flex;
  height: 24px;
  flex: 0 0 24px;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 6px;
  border-top: 1px solid var(--qp-border);
  background: var(--qp-aside);
  color: var(--qp-muted);
  font-size: 11px;
  user-select: none;
}

.sb-left,
.sb-right {
  display: flex;
  align-items: center;
  gap: 2px;
  min-width: 0;
}

.sb-item {
  display: inline-flex;
  height: 22px;
  align-items: center;
  gap: 4px;
  padding: 0 6px;
  border: 0;
  border-radius: 3px;
  background: transparent;
  color: var(--qp-muted);
  font: inherit;
  white-space: nowrap;
}

.sb-item.clickable {
  cursor: pointer;
}

.sb-item.clickable:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.sb-item.active {
  color: var(--qp-accent-text);
}

.sb-branch {
  color: var(--qp-text-2);
  font-weight: 600;
}

.sb-branch.dirty {
  color: var(--qp-warning);
}

.sb-item.has-err {
  color: var(--qp-danger);
}

.sb-item.has-warn {
  color: var(--qp-warning);
}

.sb-item.live {
  color: var(--qp-accent-text);
}

.sb-item.external {
  color: var(--qp-accent-text);
}

.diag-pair {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.muted {
  color: var(--qp-muted-2);
}

@media (max-width: 1100px) {
  .hide-md {
    display: none;
  }
}

@media (max-width: 820px) {
  .hide-sm {
    display: none;
  }
}
</style>
