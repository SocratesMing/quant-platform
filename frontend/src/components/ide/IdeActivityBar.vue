<script setup lang="ts">
export type SidebarView = 'explorer' | 'outline' | 'history'

const props = withDefaults(
  defineProps<{
    activeView: SidebarView
    sidebarOpen: boolean
    rightOpen: boolean
    bottomOpen: boolean
    errorCount?: number
    versionCount?: number
    outlineCount?: number
    dirty?: boolean
    defaultEditorLabel?: string
  }>(),
  {
    errorCount: 0,
    versionCount: 0,
    outlineCount: 0,
    dirty: false,
    defaultEditorLabel: '本地编辑器',
  },
)

const emit = defineEmits<{
  'select-view': [SidebarView]
  'toggle-right': []
  'toggle-bottom': []
  'open-external': []
}>()

const items: Array<{ id: SidebarView; title: string; shortcut: string }> = [
  { id: 'explorer', title: '资源管理器', shortcut: 'Ctrl+B' },
  { id: 'outline', title: '代码大纲', shortcut: 'Outline' },
  { id: 'history', title: '版本历史与对比', shortcut: 'History' },
]

function isActive(id: SidebarView): boolean {
  return props.sidebarOpen && props.activeView === id
}
</script>

<template>
  <nav class="activity-bar" aria-label="IDE 活动栏">
    <div class="group">
      <button
        v-for="item in items"
        :key="item.id"
        type="button"
        class="act-btn"
        :class="{ active: isActive(item.id) }"
        :title="`${item.title}（${item.shortcut}）`"
        :aria-label="item.title"
        :aria-pressed="isActive(item.id)"
        @click="emit('select-view', item.id)"
      >
        <el-icon :size="18">
          <Files v-if="item.id === 'explorer'" />
          <Memo v-else-if="item.id === 'outline'" />
          <Clock v-else />
        </el-icon>
        <span v-if="item.id === 'explorer' && dirty" class="dot-badge" title="有未保存更改" />
        <span v-else-if="item.id === 'history' && versionCount" class="count-badge">
          {{ versionCount > 99 ? '99+' : versionCount }}
        </span>
        <span v-else-if="item.id === 'outline' && outlineCount" class="count-badge subtle">
          {{ outlineCount }}
        </span>
      </button>
    </div>

    <div class="group bottom">
      <button
        type="button"
        class="act-btn"
        :class="{ active: bottomOpen }"
        title="切换底部面板（问题 / 输出 / 净值预览，Ctrl+J）"
        aria-label="切换底部面板"
        :aria-pressed="bottomOpen"
        @click="emit('toggle-bottom')"
      >
        <el-icon :size="17"><Monitor /></el-icon>
        <span v-if="errorCount" class="count-badge danger">{{ errorCount > 99 ? '99+' : errorCount }}</span>
      </button>

      <button
        type="button"
        class="act-btn"
        :class="{ active: rightOpen }"
        title="切换右侧参数配置栏"
        aria-label="切换右侧参数配置栏"
        :aria-pressed="rightOpen"
        @click="emit('toggle-right')"
      >
        <el-icon :size="17"><Operation /></el-icon>
      </button>

      <button
        type="button"
        class="act-btn"
        :title="`在 ${defaultEditorLabel} 中打开策略目录`"
        :aria-label="`在 ${defaultEditorLabel} 中打开`"
        @click="emit('open-external')"
      >
        <el-icon :size="17"><FolderOpened /></el-icon>
      </button>
    </div>
  </nav>
</template>

<style scoped>
.activity-bar {
  display: flex;
  width: 44px;
  flex: 0 0 44px;
  flex-direction: column;
  justify-content: space-between;
  padding: 6px 0;
  border-right: 1px solid var(--qp-border);
  background: var(--qp-aside);
  user-select: none;
}

.group {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.act-btn {
  position: relative;
  display: inline-flex;
  width: 44px;
  height: 40px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
  transition: color var(--qp-duration-fast) var(--qp-ease-out);
}

.act-btn:hover {
  color: var(--qp-text);
}

.act-btn.active {
  color: var(--qp-accent-text);
}

.act-btn.active::before {
  content: '';
  position: absolute;
  top: 7px;
  bottom: 7px;
  left: 0;
  width: 2px;
  border-radius: 0 2px 2px 0;
  background: var(--qp-accent);
}

.act-btn:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: -3px;
}

.dot-badge {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qp-warning);
}

.count-badge {
  position: absolute;
  right: 5px;
  bottom: 6px;
  min-width: 15px;
  height: 14px;
  padding: 0 3px;
  border-radius: 7px;
  background: var(--qp-accent);
  color: #fff;
  font-family: var(--qp-font-mono);
  font-size: 9.5px;
  font-weight: 600;
  line-height: 14px;
  text-align: center;
}

.count-badge.subtle {
  background: var(--qp-panel-2);
  border: 1px solid var(--qp-border-2);
  color: var(--qp-muted);
}

.count-badge.danger {
  background: var(--qp-danger);
}
</style>
