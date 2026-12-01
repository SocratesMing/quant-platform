<script setup lang="ts">
import type { OutlineSymbol } from '@/utils/monaco'

export interface IdeTab {
  id: string
  path: string
  label: string
  kind: 'code' | 'diff'
  readonly: boolean
  language: string
  pinned?: boolean
  /** 仅 diff 标签使用 */
  diffVersion?: number | null
  diffOriginalLabel?: string
}

const props = defineProps<{
  tabs: IdeTab[]
  activeTabId: string
  dirty: boolean
  workspaceDir: string
  activeSymbol?: OutlineSymbol | null
  wordWrap: 'on' | 'off'
  minimap: boolean
  fontSize: number
  renderSideBySide: boolean
  isDiffMode: boolean
  canRollbackVersion?: number | null
}>()

const emit = defineEmits<{
  select: [id: string]
  close: [id: string]
  'toggle-wrap': []
  'toggle-minimap': []
  'font-delta': [delta: number]
  'trigger-find': []
  'trigger-command': []
  'toggle-diff-saved': []
  'toggle-side-by-side': []
  rollback: [versionNo: number]
}>()

function extClass(tab: IdeTab): string {
  if (tab.kind === 'diff') return 'tone-diff'
  const lower = tab.path.toLowerCase()
  if (lower.endsWith('.py')) return 'tone-py'
  if (lower.endsWith('.json')) return 'tone-json'
  if (lower.endsWith('.md')) return 'tone-md'
  if (lower.endsWith('.yaml') || lower.endsWith('.yml')) return 'tone-yaml'
  return 'tone-text'
}

function activeTab(): IdeTab | undefined {
  return props.tabs.find((t) => t.id === props.activeTabId)
}

function breadcrumbs(): string[] {
  const tab = activeTab()
  if (!tab) return []
  const parts = tab.path.split('/').filter(Boolean)
  return [props.workspaceDir || 'workspace', ...parts]
}
</script>

<template>
  <div class="editor-chrome">
    <div class="tab-bar" role="tablist" aria-label="打开的文件标签页">
      <div class="tabs-scroll">
        <div
          v-for="tab in tabs"
          :key="tab.id"
          class="tab"
          :class="{ active: tab.id === activeTabId, readonly: tab.readonly }"
          role="tab"
          :aria-selected="tab.id === activeTabId"
          :title="tab.kind === 'diff' ? `${tab.diffOriginalLabel ?? '历史'} ↔ ${tab.path}` : tab.path"
          @click="emit('select', tab.id)"
          @auxclick.middle.prevent="!tab.pinned && emit('close', tab.id)"
        >
          <span class="file-dot" :class="extClass(tab)">
            {{ tab.kind === 'diff' ? '⇄' : '' }}
          </span>
          <span class="tab-label mono">{{ tab.label }}</span>
          <span v-if="tab.readonly && tab.kind === 'code'" class="ro-pill">只读</span>
          <span
            v-if="tab.path === 'strategy.py' && tab.kind === 'code' && dirty"
            class="dirty-dot"
            title="未保存"
          />
          <button
            v-if="!tab.pinned"
            type="button"
            class="close-btn"
            title="关闭标签页"
            aria-label="关闭标签页"
            @click.stop="emit('close', tab.id)"
          >
            <el-icon :size="12"><Close /></el-icon>
          </button>
        </div>
      </div>

      <div class="tab-actions">
        <button
          v-if="isDiffMode && canRollbackVersion"
          type="button"
          class="tool-btn accent"
          :title="`回滚到 v${canRollbackVersion}`"
          @click="emit('rollback', canRollbackVersion)"
        >
          <el-icon :size="13"><RefreshLeft /></el-icon>
          <span>回滚 v{{ canRollbackVersion }}</span>
        </button>

        <button
          v-if="isDiffMode"
          type="button"
          class="tool-btn"
          :class="{ active: renderSideBySide }"
          :title="renderSideBySide ? '切换为行内 Diff' : '切换为并排 Diff'"
          @click="emit('toggle-side-by-side')"
        >
          <el-icon :size="14"><Tickets /></el-icon>
          <span>{{ renderSideBySide ? '并排' : '行内' }}</span>
        </button>

        <button
          v-else
          type="button"
          class="tool-btn"
          title="对比已保存版本（Diff）"
          @click="emit('toggle-diff-saved')"
        >
          <el-icon :size="14"><Switch /></el-icon>
          <span>对比</span>
        </button>

        <span class="divider" />

        <button
          type="button"
          class="tool-icon"
          title="查找与替换（Ctrl+F）"
          aria-label="查找"
          @click="emit('trigger-find')"
        >
          <el-icon :size="14"><Search /></el-icon>
        </button>

        <button
          type="button"
          class="tool-icon"
          :class="{ active: wordWrap === 'on' }"
          title="切换自动换行（Alt+Z）"
          aria-label="切换自动换行"
          @click="emit('toggle-wrap')"
        >
          <el-icon :size="14"><Sort /></el-icon>
        </button>

        <button
          type="button"
          class="tool-icon"
          :class="{ active: minimap }"
          title="切换代码缩略图（Minimap）"
          aria-label="切换缩略图"
          @click="emit('toggle-minimap')"
        >
          <el-icon :size="14"><MapLocation /></el-icon>
        </button>

        <button
          type="button"
          class="tool-icon mono-text"
          :title="`缩小字体（当前 ${fontSize}px）`"
          aria-label="缩小字体"
          @click="emit('font-delta', -1)"
        >
          A-
        </button>
        <button
          type="button"
          class="tool-icon mono-text"
          :title="`放大字体（当前 ${fontSize}px）`"
          aria-label="放大字体"
          @click="emit('font-delta', 1)"
        >
          A+
        </button>

        <button
          type="button"
          class="tool-icon"
          title="编辑器命令面板（F1）"
          aria-label="编辑器命令面板"
          @click="emit('trigger-command')"
        >
          <el-icon :size="14"><MoreFilled /></el-icon>
        </button>
      </div>
    </div>

    <div class="breadcrumbs">
      <div class="crumbs-left">
        <template v-for="(seg, idx) in breadcrumbs()" :key="`${seg}-${idx}`">
          <span v-if="idx > 0" class="crumb-sep">›</span>
          <span class="crumb mono" :class="{ last: idx === breadcrumbs().length - 1 && !activeSymbol }">
            {{ seg }}
          </span>
        </template>
        <template v-if="activeSymbol && activeTab()?.path === 'strategy.py'">
          <span class="crumb-sep">›</span>
          <span v-if="activeSymbol.parent" class="crumb mono">{{ activeSymbol.parent }}</span>
          <span v-if="activeSymbol.parent" class="crumb-sep">›</span>
          <span class="crumb mono last symbol">{{ activeSymbol.name }}</span>
        </template>
      </div>

      <div class="crumbs-right">
        <span v-if="isDiffMode && activeTab()?.diffOriginalLabel" class="diff-legend mono">
          左侧：{{ activeTab()?.diffOriginalLabel }} · 右侧：当前 strategy.py
        </span>
        <span v-else class="shortcut-hints">
          <kbd>Ctrl S</kbd> 保存
          <kbd>Ctrl Enter</kbd> 调试
          <kbd>F1</kbd> 命令
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.editor-chrome {
  display: flex;
  flex-direction: column;
  flex: 0 0 auto;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
  user-select: none;
}

.tab-bar {
  display: flex;
  height: 35px;
  align-items: stretch;
  justify-content: space-between;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
  min-width: 0;
}

.tabs-scroll {
  display: flex;
  min-width: 0;
  flex: 1;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
}

.tabs-scroll::-webkit-scrollbar {
  display: none;
}

.tab {
  position: relative;
  display: inline-flex;
  height: 35px;
  max-width: 220px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 0 10px 0 11px;
  border-right: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
  color: var(--qp-muted);
  font-size: 12px;
  cursor: pointer;
  transition: background-color var(--qp-duration-fast) var(--qp-ease-out);
}

.tab:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text-2);
}

.tab.active {
  background: var(--qp-panel);
  color: var(--qp-text);
}

.tab.active::after {
  content: '';
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  height: 2px;
  background: var(--qp-accent);
}

.file-dot {
  display: inline-flex;
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  font-size: 11px;
}

.tone-py {
  background: #4b8bbe;
}

.tone-json {
  background: #cbcb41;
}

.tone-md {
  background: #519aba;
}

.tone-yaml {
  background: #a074c4;
}

.tone-text {
  background: var(--qp-muted-2);
}

.tone-diff {
  width: auto;
  height: auto;
  border-radius: 0;
  background: transparent;
  color: var(--qp-accent-text);
  font-weight: 700;
}

.tab-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ro-pill {
  padding: 0 4px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  color: var(--qp-muted-2);
  font-size: 10px;
  line-height: 15px;
}

.dirty-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qp-warning);
  flex: 0 0 auto;
}

.close-btn {
  display: inline-flex;
  width: 18px;
  height: 18px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: 3px;
  background: transparent;
  color: var(--qp-muted-2);
  cursor: pointer;
}

.close-btn:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.tab-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 2px;
  padding: 0 8px;
  border-left: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
}

.divider {
  width: 1px;
  height: 14px;
  margin: 0 4px;
  background: var(--qp-border);
}

.tool-btn,
.tool-icon {
  display: inline-flex;
  height: 24px;
  align-items: center;
  justify-content: center;
  gap: 4px;
  border: 0;
  border-radius: var(--qp-radius-xs);
  background: transparent;
  color: var(--qp-muted);
  font-size: 11.5px;
  cursor: pointer;
  white-space: nowrap;
}

.tool-btn {
  padding: 0 7px;
}

.tool-icon {
  width: 24px;
  padding: 0;
}

.tool-icon.mono-text {
  width: auto;
  padding: 0 5px;
  font-family: var(--qp-font-mono);
  font-size: 11px;
  font-weight: 600;
}

.tool-btn:hover,
.tool-icon:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.tool-btn.active,
.tool-icon.active {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
}

.tool-btn.accent {
  color: var(--qp-warning);
}

.breadcrumbs {
  display: flex;
  height: 24px;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 12px;
  background: var(--qp-panel);
  font-size: 11.5px;
  color: var(--qp-muted);
}

.crumbs-left {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 5px;
  overflow: hidden;
  white-space: nowrap;
}

.crumb {
  color: var(--qp-muted);
  overflow: hidden;
  text-overflow: ellipsis;
}

.crumb.last {
  color: var(--qp-text-2);
  font-weight: 500;
}

.crumb.symbol {
  color: var(--qp-accent-text);
}

.crumb-sep {
  color: var(--qp-muted-2);
  opacity: 0.7;
}

.crumbs-right {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
}

.diff-legend {
  color: var(--qp-muted);
  font-size: 11px;
}

.shortcut-hints {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--qp-muted-2);
}

.shortcut-hints kbd {
  padding: 0 4px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  background: var(--qp-panel-2);
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: 10px;
  line-height: 16px;
}

@media (max-width: 960px) {
  .shortcut-hints {
    display: none;
  }
}
</style>
