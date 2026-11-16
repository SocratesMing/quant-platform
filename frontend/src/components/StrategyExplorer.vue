<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { strategyApi } from '@/api'
import type { StrategyFileEntry, StrategyWorkspace } from '@/types'

interface TreeNode {
  key: string
  name: string
  path: string
  kind: 'file' | 'dir'
  size: number
  editable: boolean
  children?: TreeNode[]
}

interface TreeInstance {
  filter: (value: string) => void
  setCurrentKey: (key?: string | null) => void
}

const props = withDefaults(
  defineProps<{
    workspace: StrategyWorkspace | null
    loading?: boolean
    active?: string
  }>(),
  { loading: false, active: '' },
)

const emit = defineEmits<{ open: [path: string]; refresh: [] }>()

const opening = ref(false)
const filterText = ref('')
const treeRef = ref<TreeInstance | null>(null)

const editorOptions = computed(() =>
  (props.workspace?.editors ?? []).filter((item) => item.key !== 'custom' || item.available),
)

function toNode(entry: StrategyFileEntry): TreeNode {
  return {
    key: entry.path,
    name: entry.name,
    path: entry.path,
    kind: entry.kind,
    size: entry.size,
    editable: entry.editable,
  }
}

const treeData = computed<TreeNode[]>(() => {
  const entries = props.workspace?.entries ?? []
  const rootFiles = entries
    .filter((item) => item.kind === 'file' && !item.parent)
    .sort((left, right) => {
      if (left.name === 'strategy.py') return -1
      if (right.name === 'strategy.py') return 1
      return left.name.localeCompare(right.name)
    })
    .map(toNode)
  const directoryOrder = ['versions', 'backtests', 'logs']
  const directories = entries
    .filter((item) => item.kind === 'dir')
    .sort((left, right) => {
      const leftIndex = directoryOrder.indexOf(left.name)
      const rightIndex = directoryOrder.indexOf(right.name)
      if (leftIndex >= 0 || rightIndex >= 0) {
        return (leftIndex >= 0 ? leftIndex : 99) - (rightIndex >= 0 ? rightIndex : 99)
      }
      return left.name.localeCompare(right.name)
    })
    .map((directory) => ({
      ...toNode(directory),
      children: entries
        .filter((item) => item.kind === 'file' && item.parent === directory.path)
        .sort((left, right) => right.name.localeCompare(left.name))
        .map(toNode),
    }))

  return [
    {
      key: '__workspace_root__',
      name: '策略工作区',
      path: '',
      kind: 'dir',
      size: 0,
      editable: false,
      children: [...rootFiles, ...directories],
    },
  ]
})

const defaultExpandedKeys = computed(() => [
  '__workspace_root__',
  ...(props.workspace?.entries ?? [])
    .filter((item) => item.kind === 'dir')
    .map((item) => item.path),
])

const treeProps = {
  children: 'children',
  label: 'name',
}

function filterNode(value: string, data: TreeNode): boolean {
  if (!value.trim()) return true
  const term = value.trim().toLowerCase()
  if (data.kind === 'dir') {
    return Boolean(data.children?.some((child) => filterNode(value, child)))
  }
  return `${data.name} ${data.path}`.toLowerCase().includes(term)
}

function onNodeClick(data: TreeNode): void {
  if (data.kind === 'file') emit('open', data.path)
}

function sizeText(size: number): string {
  if (!size) return ''
  if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  if (size >= 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${size} B`
}

async function openWith(editor: string, path?: string): Promise<void> {
  opening.value = true
  try {
    const result = await strategyApi.openWorkspace(props.workspace?.strategy_id ?? 0, {
      editor,
      path,
    })
    if (result.ok) {
      ElMessage.success(result.message || `已用 ${result.label} 打开`)
    } else {
      ElMessage.warning(result.message || `未能打开（${result.label}）`)
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '打开目录失败')
  } finally {
    opening.value = false
  }
}

async function copyPath(): Promise<void> {
  const path = props.workspace?.root ?? ''
  if (!path) return
  try {
    await navigator.clipboard.writeText(path)
    ElMessage.success('目录路径已复制')
  } catch {
    ElMessage.warning(`复制失败，手动复制：${path}`)
  }
}

watch(filterText, (value) => treeRef.value?.filter(value))

watch(
  [() => props.active, treeData],
  async () => {
    await nextTick()
    treeRef.value?.setCurrentKey(props.active || null)
  },
  { immediate: true },
)
</script>

<template>
  <div class="explorer" v-loading="loading">
    <div class="toolbar">
      <el-button-group>
        <el-button
          size="small"
          type="primary"
          plain
          :loading="opening"
          @click="openWith(workspace?.default_editor ?? 'auto')"
        >
          <el-icon><FolderOpened /></el-icon>打开目录
        </el-button>
        <el-dropdown trigger="click" @command="(command: string) => openWith(command)">
          <el-button size="small" type="primary" plain class="caret" aria-label="选择外部编辑器">
            <el-icon><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item
                v-for="editor in editorOptions"
                :key="editor.key"
                :command="editor.key"
                :disabled="!editor.available"
              >
                {{ editor.label }}
                <span v-if="!editor.available" class="muted">（未安装）</span>
              </el-dropdown-item>
              <el-dropdown-item command="none" divided>仅返回路径</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </el-button-group>
      <el-button size="small" text @click="copyPath">
        <el-icon><CopyDocument /></el-icon>路径
      </el-button>
      <el-button size="small" text @click="emit('refresh')">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </div>

    <el-input
      v-model="filterText"
      clearable
      size="small"
      placeholder="筛选文件或目录"
      aria-label="筛选策略文件"
    >
      <template #prefix><el-icon><Search /></el-icon></template>
    </el-input>

    <div class="tree-shell">
      <el-tree
        ref="treeRef"
        :data="treeData"
        :props="treeProps"
        node-key="key"
        highlight-current
        default-expand-all
        :default-expanded-keys="defaultExpandedKeys"
        :expand-on-click-node="true"
        :filter-node-method="filterNode"
        empty-text="策略目录为空"
        @node-click="onNodeClick"
      >
        <template #default="{ data }">
          <div
            class="tree-node"
            :class="{ directory: data.kind === 'dir', editable: data.editable }"
            :title="data.path || data.name"
          >
            <el-icon class="kind-icon">
              <FolderOpened v-if="data.kind === 'dir'" />
              <Document v-else />
            </el-icon>
            <span class="node-name">{{ data.name }}</span>
            <span v-if="data.kind === 'dir'" class="node-count">
              {{ data.children?.length ?? 0 }}
            </span>
            <span v-else-if="data.editable" class="node-badge">可编辑</span>
            <span v-else class="node-size">{{ sizeText(data.size) }}</span>
          </div>
        </template>
      </el-tree>
    </div>

    <div class="hint">
      目录树由 Element Plus Tree 提供。只有 <span class="mono">strategy.py</span>
      能在这里编辑并保存为新版本，其余文件为只读快照。
    </div>
  </div>
</template>

<style scoped>
.explorer {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.toolbar .caret {
  padding: 0 4px;
}

.tree-shell {
  min-height: 340px;
  max-height: 580px;
  overflow: auto;
  padding: 8px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-3);
  scrollbar-gutter: stable;
}

.tree-shell :deep(.el-tree) {
  --el-tree-node-hover-bg-color: var(--qp-panel-2);
  background: transparent;
  color: var(--qp-text-2);
  font-size: 12px;
}

.tree-shell :deep(.el-tree-node__content) {
  height: 32px;
  border-radius: var(--qp-radius-sm);
}

.tree-shell :deep(.el-tree-node__content:hover) {
  color: var(--qp-text);
}

.tree-shell :deep(.el-tree-node.is-current > .el-tree-node__content) {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.tree-shell :deep(.el-tree-node:focus-visible > .el-tree-node__content) {
  outline: 2px solid var(--qp-focus);
  outline-offset: -2px;
}

.tree-node {
  display: flex;
  min-width: 0;
  flex: 1;
  align-items: center;
  gap: 6px;
  padding-right: 4px;
}

.tree-node.directory {
  color: var(--qp-text-2);
  font-weight: 500;
}

.tree-node.editable .node-name {
  color: var(--qp-text);
  font-weight: 600;
}

.kind-icon {
  flex: 0 0 auto;
  color: var(--qp-muted);
}

.directory .kind-icon {
  color: var(--qp-accent-text);
}

.node-name {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-count,
.node-size {
  flex: 0 0 auto;
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: 11px;
}

.node-badge {
  flex: 0 0 auto;
  color: var(--qp-accent-text);
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  padding: 0 5px;
  border: 1px solid var(--qp-accent-border);
  border-radius: var(--qp-radius-xs);
}

.hint {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.6;
}

.hint .mono {
  color: var(--qp-accent-text);
}

@media (max-width: 900px) {
  .tree-shell {
    min-height: 240px;
    max-height: 360px;
  }
}
</style>
