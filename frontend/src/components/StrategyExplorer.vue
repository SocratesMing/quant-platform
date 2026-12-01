<script setup lang="ts">
/**
 * 策略目录树：交互与视觉对齐 VS Code 的资源管理器。
 *
 * 与 Element Plus Tree 的差别：
 * 1. 行高更紧凑（24px）、无卡片式留白，缩进用竖向导引线表达层级；
 * 2. 折叠箭头只在目录行出现，文件行留同宽占位保证图标对齐；
 * 3. 文件按扩展名着色（.py / .json / .md / .log），目录用文件夹图标；
 * 4. 键盘可用：↑↓ 移动、←→ 折叠 / 展开、Enter 打开，滚动保持选中行可见。
 */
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
  extension: string
  children: TreeNode[]
}

interface Row {
  node: TreeNode
  depth: number
}

const ROOT_KEY = '__workspace_root__'

/** 文件图标配色：key 为小写扩展名，未列出的走 file 默认色。 */
const FILE_TONES: Record<string, string> = {
  py: 'py',
  json: 'json',
  md: 'md',
  markdown: 'md',
  log: 'log',
  csv: 'csv',
  txt: 'text',
  yaml: 'yaml',
  yml: 'yaml',
}

const props = withDefaults(
  defineProps<{
    workspace: StrategyWorkspace | null
    loading?: boolean
    active?: string
    /** 嵌入 VS Code 工作台时隐藏自带底部状态条，避免与 IDE 状态栏重复 */
    compact?: boolean
  }>(),
  { loading: false, active: '', compact: false },
)

const emit = defineEmits<{ open: [path: string]; diffVersion: [versionNo: number]; refresh: [] }>()

const hostRef = ref<HTMLElement | null>(null)
const opening = ref(false)
const filterText = ref('')
const expanded = ref<Set<string>>(new Set([ROOT_KEY]))
const focusedKey = ref('')

const collator = new Intl.Collator('zh-Hans-CN', { numeric: true, sensitivity: 'base' })

const editorOptions = computed(() =>
  (props.workspace?.editors ?? []).filter((item) => item.key !== 'custom' || item.available),
)

function extensionOf(name: string): string {
  const index = name.lastIndexOf('.')
  if (index <= 0 || index === name.length - 1) return ''
  return name.slice(index + 1).toLowerCase()
}

function toNode(entry: StrategyFileEntry): TreeNode {
  return {
    key: entry.path,
    name: entry.name,
    path: entry.path,
    kind: entry.kind,
    size: entry.size,
    editable: entry.editable,
    extension: entry.kind === 'file' ? extensionOf(entry.name) : '',
    children: [],
  }
}

const treeData = computed<TreeNode>(() => {
  const entries = props.workspace?.entries ?? []
  const root: TreeNode = {
    key: ROOT_KEY,
    name: props.workspace?.directory || '策略工作区',
    path: '',
    kind: 'dir',
    size: 0,
    editable: false,
    extension: '',
    children: [],
  }

  const directories = new Map<string, TreeNode>()
  for (const entry of entries) {
    if (entry.kind === 'dir') directories.set(entry.path, toNode(entry))
  }

  const rootFiles: TreeNode[] = []
  for (const entry of entries) {
    if (entry.kind !== 'file') continue
    const node = toNode(entry)
    const parent = entry.parent ? directories.get(entry.parent) : undefined
    if (parent) parent.children.push(node)
    else rootFiles.push(node)
  }

  // 目录内按编号倒序（v3 → v1，run-12 → run-9），最新内容排在最上面
  for (const directory of directories.values()) {
    directory.children.sort((left, right) => collator.compare(right.name, left.name))
  }

  rootFiles.sort((left, right) => collator.compare(left.name, right.name))
  // strategy.py 是唯一可编辑的入口文件，固定放在文件列表最前面
  const entryIndex = rootFiles.findIndex((item) => item.name === 'strategy.py')
  if (entryIndex > 0) rootFiles.unshift(...rootFiles.splice(entryIndex, 1))

  root.children = [
    ...rootFiles,
    ...[...directories.values()].sort((left, right) => collator.compare(left.name, right.name)),
  ]
  return root
})

const filtering = computed(() => Boolean(filterText.value.trim()))

const rows = computed<Row[]>(() => {
  const keyword = filterText.value.trim().toLowerCase()
  const output: Row[] = []
  const visit = (node: TreeNode, depth: number) => {
    if (keyword && !hits(node, keyword)) return
    output.push({ node, depth })
    if (node.kind !== 'dir') return
    // 有筛选词时临时全展开，方便直接看到命中文件
    if (keyword || expanded.value.has(node.key)) {
      for (const child of node.children) visit(child, depth + 1)
    }
  }
  visit(treeData.value, 0)
  return output
})

function hits(node: TreeNode, keyword: string): boolean {
  if (node.key === ROOT_KEY) return true
  if (`${node.name} ${node.path}`.toLowerCase().includes(keyword)) return true
  return node.children.some((child) => hits(child, keyword))
}

function findNode(node: TreeNode, key: string): TreeNode | null {
  if (node.key === key) return node
  for (const child of node.children) {
    const found = findNode(child, key)
    if (found) return found
  }
  return null
}

const activeNode = computed(() => (props.active ? findNode(treeData.value, props.active) : null))

const statusText = computed(() => {
  const node = activeNode.value
  if (!node) return '未选择文件'
  return `${node.path || node.name} · ${node.editable ? '可编辑' : '只读'}`
})

const allExpanded = computed(() => {
  const directories = (props.workspace?.entries ?? []).filter((item) => item.kind === 'dir')
  return directories.length > 0 && directories.every((item) => expanded.value.has(item.path))
})

function isExpanded(key: string): boolean {
  return filtering.value || expanded.value.has(key)
}

function toggle(key: string): void {
  const next = new Set(expanded.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expanded.value = next
}

function toggleAll(): void {
  if (allExpanded.value) {
    expanded.value = new Set([ROOT_KEY])
    return
  }
  const next = new Set<string>([ROOT_KEY])
  for (const entry of props.workspace?.entries ?? []) {
    if (entry.kind === 'dir') next.add(entry.path)
  }
  expanded.value = next
}

function toneOf(node: TreeNode): string {
  if (node.kind === 'dir') return 'dir'
  return FILE_TONES[node.extension] ?? 'file'
}

function sizeText(size: number): string {
  if (!size) return ''
  if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  if (size >= 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${size} B`
}

function versionNumberOf(path: string): number | null {
  const matched = /^versions\/v(\d+)\.py$/.exec(path)
  return matched ? Number(matched[1]) : null
}

function titleOf(node: TreeNode): string {
  if (node.kind === 'dir') return node.path || (props.workspace?.root ?? node.name)
  return [node.path, sizeText(node.size)].filter(Boolean).join(' · ')
}

function activate(node: TreeNode): void {
  focusedKey.value = node.key
  hostRef.value?.focus()
  if (node.kind === 'dir') toggle(node.key)
  else emit('open', node.path)
}

function scrollRowIntoView(index: number): void {
  if (index < 0) return
  const element = hostRef.value?.querySelector<HTMLElement>(`[data-row="${index}"]`)
  element?.scrollIntoView({ block: 'nearest' })
}

function focusAt(index: number): void {
  const list = rows.value
  if (!list.length) return
  const clamped = Math.max(0, Math.min(list.length - 1, index))
  focusedKey.value = list[clamped].node.key
  scrollRowIntoView(clamped)
}

function indexOfKey(key: string): number {
  return rows.value.findIndex((row) => row.node.key === key)
}

function onKeydown(event: KeyboardEvent): void {
  const list = rows.value
  if (!list.length) return
  const index = indexOfKey(focusedKey.value)

  switch (event.key) {
    case 'ArrowDown':
      event.preventDefault()
      focusAt(index < 0 ? 0 : index + 1)
      break
    case 'ArrowUp':
      event.preventDefault()
      focusAt(index < 0 ? list.length - 1 : index - 1)
      break
    case 'Home':
      event.preventDefault()
      focusAt(0)
      break
    case 'End':
      event.preventDefault()
      focusAt(list.length - 1)
      break
    case 'ArrowRight': {
      event.preventDefault()
      const row = list[index]
      if (!row) {
        focusAt(0)
        break
      }
      if (row.node.kind === 'dir') {
        if (isExpanded(row.node.key)) focusAt(index + 1)
        else toggle(row.node.key)
      }
      break
    }
    case 'ArrowLeft': {
      event.preventDefault()
      const row = list[index]
      if (!row) break
      if (row.node.kind === 'dir' && isExpanded(row.node.key)) {
        toggle(row.node.key)
        break
      }
      const path = row.node.path
      const parentKey = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ROOT_KEY
      const parentIndex = indexOfKey(parentKey)
      if (parentIndex >= 0) focusAt(parentIndex)
      break
    }
    case 'Enter':
    case ' ': {
      event.preventDefault()
      const row = list[index]
      if (row) activate(row.node)
      break
    }
    default:
      break
  }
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

// 目录树刷新后，把新出现的目录补进展开集合（不覆盖用户手动折叠的目录）
watch(
  () => props.workspace?.entries,
  () => {
    const next = new Set(expanded.value)
    next.add(ROOT_KEY)
    for (const entry of props.workspace?.entries ?? []) {
      if (entry.kind === 'dir') next.add(entry.path)
    }
    expanded.value = next
  },
  { immediate: true },
)

// 外部切换当前文件（如从版本历史跳到 versions/v3.py）时展开父目录并滚动到可见
watch(
  [() => props.active, treeData],
  async ([key]) => {
    if (!key) return
    focusedKey.value = key
    const parts = key.split('/')
    if (parts.length > 1) {
      const next = new Set(expanded.value)
      next.add(ROOT_KEY)
      for (let depth = 1; depth < parts.length; depth += 1) {
        next.add(parts.slice(0, depth).join('/'))
      }
      expanded.value = next
    }
    await nextTick()
    scrollRowIntoView(indexOfKey(key))
  },
  { immediate: true },
)
</script>

<template>
  <div class="explorer" v-loading="loading">
    <div class="head">
      <span class="title">资源管理器</span>
      <div class="head-actions">
        <button
          type="button"
          class="icon-btn"
          :title="allExpanded ? '全部折叠' : '全部展开'"
          :aria-label="allExpanded ? '全部折叠' : '全部展开'"
          @click="toggleAll"
        >
          <el-icon><Fold v-if="allExpanded" /><Expand v-else /></el-icon>
        </button>
        <button
          type="button"
          class="icon-btn"
          title="刷新目录"
          aria-label="刷新目录"
          @click="emit('refresh')"
        >
          <el-icon><Refresh /></el-icon>
        </button>
      </div>
    </div>

    <div class="pathbar">
      <button
        type="button"
        class="path mono"
        :title="workspace?.root ?? '策略目录暂不可用'"
        @click="copyPath"
      >
        {{ workspace?.relative_root ?? '--' }}
      </button>
      <el-dropdown trigger="click" @command="(command: string) => openWith(command)">
        <span class="open-with">
          <el-button
            size="small"
            text
            :loading="opening"
            @click.stop="openWith(workspace?.default_editor ?? 'auto')"
          >
            <el-icon><FolderOpened /></el-icon>打开
          </el-button>
          <el-button size="small" text class="caret" aria-label="选择外部编辑器">
            <el-icon><ArrowDown /></el-icon>
          </el-button>
        </span>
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
    </div>

    <div class="search">
      <el-input
        v-model="filterText"
        clearable
        size="small"
        placeholder="筛选文件或目录"
        aria-label="筛选策略文件"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
    </div>

    <div
      ref="hostRef"
      class="tree"
      role="tree"
      aria-label="策略文件目录树"
      tabindex="0"
      @keydown="onKeydown"
    >
      <div v-if="!rows.length" class="empty">策略目录为空</div>
      <div
        v-for="(row, index) in rows"
        :key="row.node.key"
        class="row"
        :class="{
          folder: row.node.kind === 'dir',
          selected: row.node.key === active,
          focused: row.node.key === focusedKey,
        }"
        :data-row="index"
        role="treeitem"
        :aria-level="row.depth + 1"
        :aria-expanded="row.node.kind === 'dir' ? isExpanded(row.node.key) : undefined"
        :aria-selected="row.node.key === active"
        :title="titleOf(row.node)"
        @click="activate(row.node)"
      >
        <span v-for="guide in row.depth" :key="`guide-${guide}`" class="guide" aria-hidden="true" />
        <span
          class="twistie"
          aria-hidden="true"
          @click.stop="row.node.kind === 'dir' && toggle(row.node.key)"
        >
          <svg
            v-if="row.node.kind === 'dir'"
            class="chevron"
            :class="{ open: isExpanded(row.node.key) }"
            viewBox="0 0 16 16"
          >
            <path
              d="M6 4l4 4-4 4"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </span>
        <svg class="ficon" :class="`tone-${toneOf(row.node)}`" viewBox="0 0 16 16" aria-hidden="true">
          <template v-if="row.node.kind === 'dir'">
            <path
              d="M1.6 4.1c0-.7.6-1.3 1.3-1.3h2.9c.4 0 .7.2.9.5l.6.9h5.8c.7 0 1.3.6 1.3 1.3v.5H1.6z"
              fill="currentColor"
              opacity=".55"
            />
            <path
              d="M1.6 4.9h12.8v6.7c0 .8-.6 1.4-1.4 1.4H3c-.8 0-1.4-.6-1.4-1.4z"
              fill="currentColor"
            />
          </template>
          <template v-else>
            <path
              d="M9.3 1.4H4.9c-.9 0-1.6.7-1.6 1.6v10c0 .9.7 1.6 1.6 1.6h6.2c.9 0 1.6-.7 1.6-1.6V5.2z"
              fill="currentColor"
            />
            <path d="M9.3 1.4 13 5.2h-2.9c-.5 0-.8-.4-.8-.8z" fill="#fff" opacity=".45" />
          </template>
        </svg>
        <span class="name">{{ row.node.name }}</span>
        <span v-if="row.node.editable" class="editable-dot" title="可在平台内编辑" />
        <button
          v-if="versionNumberOf(row.node.path) !== null"
          type="button"
          class="row-action"
          title="与当前 strategy.py 进行 Diff 对比"
          @click.stop="emit('diffVersion', versionNumberOf(row.node.path)!)"
        >
          对比
        </button>
      </div>
    </div>

    <div v-if="!compact" class="statusbar">
      <span class="mono">{{ statusText }}</span>
    </div>
  </div>
</template>

<style scoped>
.explorer {
  --fs-dir: #7f93bd;
  --fs-py: #4b8bbe;
  --fs-json: #cbcb41;
  --fs-md: #519aba;
  --fs-log: #8c8f9a;
  --fs-csv: #89b04b;
  --fs-text: #9aa0ad;
  --fs-yaml: #a074c4;

  display: flex;
  height: 100%;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  background: var(--qp-panel-3);
}

:global(html:not(.dark)) .explorer {
  --fs-dir: #5b7099;
  --fs-py: #2f6f95;
  --fs-json: #8a7d10;
  --fs-md: #2f6f95;
  --fs-log: #6a6d78;
  --fs-csv: #4e7a22;
  --fs-text: #6a6d78;
  --fs-yaml: #7a4fa0;
}

.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 6px 4px 10px;
}

.title {
  overflow: hidden;
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

.head-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 2px;
}

.icon-btn {
  display: inline-flex;
  width: 22px;
  height: 22px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
}

.icon-btn:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.icon-btn:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: -2px;
}

.pathbar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 4px 4px 10px;
}

.path {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--qp-muted-2);
  font-size: 11px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.path:hover {
  color: var(--qp-text-2);
  text-decoration: underline dotted;
}

.open-with {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
}

.open-with :deep(.el-button) {
  height: 22px;
  padding: 0 4px;
  color: var(--qp-muted);
  font-size: 11px;
}

.open-with :deep(.el-button:hover) {
  color: var(--qp-text);
}

.caret {
  margin-left: -2px;
}

.search {
  padding: 0 8px 6px;
}

.search :deep(.el-input__wrapper) {
  height: 26px;
  padding: 0 8px;
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  box-shadow: inset 0 0 0 1px var(--qp-border);
}

.search :deep(.el-input__wrapper.is-focus) {
  box-shadow: inset 0 0 0 1px var(--qp-accent-border);
}

.search :deep(.el-input__inner) {
  font-size: 12px;
}

.tree {
  min-height: 0;
  flex: 1;
  overflow: auto;
  padding: 2px 0 8px;
  outline: none;
  scrollbar-gutter: stable;
}

.tree:focus-visible {
  box-shadow: inset 0 0 0 1px var(--qp-accent-border);
}

.row {
  display: flex;
  height: 24px;
  align-items: center;
  padding-right: 8px;
  padding-left: 4px;
  color: var(--qp-text-2);
  font-size: 12.5px;
  line-height: 24px;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}

.row:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.row.selected {
  background: var(--qp-accent-bg);
  box-shadow: inset 2px 0 0 var(--qp-accent);
  color: var(--qp-text);
}

.row.focused:not(.selected) {
  box-shadow: inset 0 0 0 1px var(--qp-border-2);
}

.row.folder .name {
  color: var(--qp-text-2);
  font-weight: 500;
}

.guide {
  flex: 0 0 14px;
  width: 14px;
  height: 100%;
  border-left: 1px solid var(--qp-border);
  opacity: 0.7;
}

.twistie {
  display: inline-flex;
  width: 16px;
  height: 16px;
  flex: 0 0 16px;
  align-items: center;
  justify-content: center;
  color: var(--qp-muted);
}

.chevron {
  width: 12px;
  height: 12px;
  transition: transform var(--qp-duration-fast) var(--qp-ease-out);
}

.chevron.open {
  transform: rotate(90deg);
}

.row:hover .twistie {
  color: var(--qp-text-2);
}

.ficon {
  width: 15px;
  height: 15px;
  flex: 0 0 15px;
  margin-right: 5px;
}

.tone-dir {
  color: var(--fs-dir);
}

.tone-py {
  color: var(--fs-py);
}

.tone-json {
  color: var(--fs-json);
}

.tone-md {
  color: var(--fs-md);
}

.tone-log,
.tone-text {
  color: var(--fs-text);
}

.tone-csv {
  color: var(--fs-csv);
}

.tone-yaml {
  color: var(--fs-yaml);
}

.tone-file {
  color: var(--qp-muted);
}

.name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.editable-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 6px;
  margin-left: 6px;
  border-radius: 50%;
  background: var(--qp-accent);
  opacity: 0.8;
}

.row-action {
  display: none;
  margin-left: auto;
  padding: 0 5px;
  height: 18px;
  border: 1px solid var(--qp-border-2);
  border-radius: 3px;
  background: var(--qp-panel);
  color: var(--qp-accent-text);
  font-size: 10.5px;
  line-height: 16px;
  cursor: pointer;
}

.row:hover .row-action,
.row.selected .row-action {
  display: inline-flex;
  align-items: center;
}

.row-action:hover {
  border-color: var(--qp-accent);
  background: var(--qp-accent-bg);
}

.empty {
  padding: 18px 12px;
  color: var(--qp-muted);
  font-size: 12px;
  text-align: center;
}

.statusbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-top: 1px solid var(--qp-border);
  color: var(--qp-muted);
  font-size: 11px;
}

.statusbar .mono {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.muted {
  color: var(--qp-muted-2);
}

@media (max-width: 900px) {
  .tree {
    min-height: 220px;
    max-height: 380px;
  }
}
</style>
