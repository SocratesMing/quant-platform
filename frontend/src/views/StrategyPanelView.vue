<script setup lang="ts">
/**
 * 策略面板 · VS Code 风格内置量化 Web IDE 工作台。
 *
 * 五区结构：
 * 1. 顶部紧凑命令栏：返回 / 策略元信息 / 版本标签 / 运行调试 / 保存 / 对比 / 布局开关 / 全屏专注模式；
 * 2. 左侧活动栏 + 可折叠主侧栏（资源管理器 / 代码大纲 / 版本历史）；
 * 3. 中央多标签编辑区（标签栏 + 面包屑 + Monaco 代码/Diff 编辑器，保留各标签光标与撤销栈）；
 * 4. 可拖拽底部面板（问题诊断 / 调试输出终端 / 净值与信号预览）；
 * 5. 右侧可折叠参数检查器 + 底部 VS Code 状态栏。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { strategyApi } from '@/api'
import { useStrategyStore } from '@/stores/strategy'
import type {
  DebugResult,
  EquityPoint,
  ParamSpec,
  StrategyAnalyzeResponse,
  StrategyDiagnostic,
  StrategyFileContent,
  StrategyWorkspace,
} from '@/types'
import StrategyCodeEditor, { type CursorState } from '@/components/StrategyCodeEditor.vue'
import StrategyExplorer from '@/components/StrategyExplorer.vue'
import ParamForm from '@/components/ParamForm.vue'
import ResizableDivider from '@/components/ResizableDivider.vue'
import IdeActivityBar, { type SidebarView } from '@/components/ide/IdeActivityBar.vue'
import IdeOutlinePanel from '@/components/ide/IdeOutlinePanel.vue'
import IdeHistoryPanel from '@/components/ide/IdeHistoryPanel.vue'
import IdeEditorTabs, { type IdeTab } from '@/components/ide/IdeEditorTabs.vue'
import IdeBottomPanel, { type BottomTabKey } from '@/components/ide/IdeBottomPanel.vue'
import IdeStatusBar from '@/components/ide/IdeStatusBar.vue'
import {
  languageDisplayLabel,
  parsePythonOutline,
  resolveMonacoLanguage,
} from '@/utils/monaco'
import { dateTimeShort } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { readPanelWidth, readWorkspace, writeWorkspace } from '@/utils/workspaceStorage'

const props = defineProps<{ id: number }>()
const router = useRouter()
const store = useStrategyStore()

const editorRef = ref<InstanceType<typeof StrategyCodeEditor> | null>(null)

// 策略核心数据
const code = ref('')
const params = ref<Record<string, unknown>>({})
const specs = ref<ParamSpec[]>([])
const debugResult = ref<DebugResult | null>(null)
const outputLogs = ref<string[]>([])
const running = ref(false)
const saving = ref(false)
const workspace = ref<StrategyWorkspace | null>(null)
const workspaceLoading = ref(false)
const analysisDiagnostics = ref<StrategyDiagnostic[]>([])
const analyzing = ref(false)

// 多标签页与文件内容缓存
const tabs = ref<IdeTab[]>([
  {
    id: 'strategy.py',
    path: 'strategy.py',
    label: 'strategy.py',
    kind: 'code',
    readonly: false,
    language: 'python',
    pinned: true,
  },
])
const activeTabId = ref('strategy.py')
const fileContentCache = ref<Record<string, StrategyFileContent>>({})
const fileLoading = ref(false)
const diffOriginalCache = ref<Record<string, string>>({})

// IDE 工作台布局与编辑器偏好（本地持久化；窄屏自动收起右侧参数栏避免挤压代码区）
const isNarrowInitial = typeof window !== 'undefined' && window.innerWidth < 1120
const sidebarView = ref<SidebarView>('explorer')
const sidebarOpen = ref(readWorkspace<boolean>('ide.sidebarOpen', true))
const rightOpen = ref(isNarrowInitial ? false : readWorkspace<boolean>('ide.rightOpen', true))
const bottomOpen = ref(readWorkspace<boolean>('ide.bottomOpen', true))
const bottomMaximized = ref(false)
const bottomTab = ref<BottomTabKey>('preview')
const fullscreen = ref(false)

const leftWidth = ref(readPanelWidth('layout.strategyLeft', 252, 200, 380))
const rightWidth = ref(readPanelWidth('layout.strategyRight', 320, 260, 460))
const bottomHeight = ref(readPanelWidth('layout.strategyBottom', 240, 140, 480))

const minimap = ref(readWorkspace<boolean>('ide.minimap', true))
const wordWrap = ref<'on' | 'off'>(readWorkspace<'on' | 'off'>('ide.wordWrap', 'off'))
const fontSize = ref(readWorkspace<number>('ide.fontSize', 13))
const renderSideBySide = ref(readWorkspace<boolean>('ide.diffSideBySide', true))
const cursor = ref<CursorState>({ line: 1, column: 1, selectionLength: 0 })

let analysisTimer: number | null = null
let analysisRequestId = 0
let releasePageRefresh: (() => void) | null = null

const markets: Record<string, string> = {
  a_share: 'A 股',
  futures: '期货',
  metals: '贵金属',
  forex: '外汇',
  us_stock: '美股',
  hk_stock: '港股',
}

const periods: Record<string, string> = {
  '1m': '1 分钟',
  '5m': '5 分钟',
  '15m': '15 分钟',
  '30m': '30 分钟',
  '60m': '60 分钟',
  '1d': '日线',
  '1w': '周线',
}

const statusLabels: Record<string, string> = {
  draft: '草稿',
  running: '运行中',
  stopped: '已停止',
  archived: '已归档',
  error: '异常',
}

const statusTones: Record<string, 'success' | 'info' | 'warning' | 'danger'> = {
  draft: 'info',
  running: 'success',
  stopped: 'info',
  archived: 'info',
  error: 'danger',
}

const strategy = computed(() => store.current)
const versions = computed(() =>
  [...(strategy.value?.versions ?? [])].sort((a, b) => b.version_no - a.version_no),
)
const statusText = computed(() => statusLabels[strategy.value?.status ?? ''] ?? strategy.value?.status ?? '--')
const statusTone = computed<'success' | 'info' | 'warning' | 'danger'>(
  () => statusTones[strategy.value?.status ?? ''] ?? 'info',
)
const analysisErrors = computed(
  () => analysisDiagnostics.value.filter((item) => item.severity === 'error').length,
)
const analysisWarnings = computed(
  () => analysisDiagnostics.value.filter((item) => item.severity === 'warning').length,
)
const dirty = computed(() => Boolean(strategy.value && code.value !== strategy.value.code))

const activeTab = computed(
  () => tabs.value.find((tab) => tab.id === activeTabId.value) ?? tabs.value[0],
)
const isDiffMode = computed(() => activeTab.value?.kind === 'diff')
const isEditingMain = computed(
  () => activeTab.value?.path === 'strategy.py' && activeTab.value?.kind === 'code',
)

const activeEditorValue = computed({
  get(): string {
    const tab = activeTab.value
    if (!tab) return code.value
    if (tab.path === 'strategy.py') return code.value
    return fileContentCache.value[tab.path]?.content ?? ''
  },
  set(nextValue: string) {
    const tab = activeTab.value
    if (!tab || tab.readonly) return
    if (tab.path === 'strategy.py') {
      code.value = nextValue
    }
  },
})

const activeDiffOriginal = computed(() => {
  const tab = activeTab.value
  if (!tab || tab.kind !== 'diff') return ''
  return diffOriginalCache.value[tab.id] ?? strategy.value?.code ?? ''
})

const activeEditorLanguage = computed(() => {
  const tab = activeTab.value
  if (!tab) return 'python'
  return resolveMonacoLanguage(tab.language || tab.path)
})

const activeLanguageLabel = computed(() => languageDisplayLabel(activeEditorLanguage.value))

const outlineSymbols = computed(() => parsePythonOutline(code.value))

const activeSymbol = computed(() => {
  if (activeTab.value?.path !== 'strategy.py') return null
  let matched = null
  for (const sym of outlineSymbols.value) {
    if (sym.line <= cursor.value.line) matched = sym
    else break
  }
  return matched
})

const activeExplorerPath = computed(() => {
  const tab = activeTab.value
  if (!tab) return 'strategy.py'
  if (tab.kind === 'diff' && tab.diffVersion) return `versions/v${tab.diffVersion}.py`
  return tab.path
})

const marketMeta = computed(() => {
  const detail = strategy.value
  if (!detail) return ''
  return [markets[detail.market] ?? detail.market, detail.symbol, periods[detail.period] ?? detail.period]
    .filter(Boolean)
    .join(' · ')
})

const defaultEditorLabel = computed(() => {
  const key = workspace.value?.default_editor ?? 'vscode'
  const found = workspace.value?.editors.find((item) => item.key === key)
  return found?.label ?? 'VS Code'
})

const equityPreview = computed<EquityPoint[]>(() =>
  (debugResult.value?.tail_equity ?? []).map((point) => ({
    time: point.time,
    equity: point.equity * 1_000_000,
    benchmark: point.benchmark * 1_000_000,
    drawdown: 0,
    position: point.position,
  })),
)

const effectiveBottomHeight = computed(() => {
  if (!bottomOpen.value) return 0
  return bottomMaximized.value ? 520 : bottomHeight.value
})

const workbenchGridStyle = computed(() => ({
  '--ide-left-width': sidebarOpen.value ? `${leftWidth.value}px` : '0px',
  '--ide-right-width': rightOpen.value ? `${rightWidth.value}px` : '0px',
  '--ide-bottom-height': `${effectiveBottomHeight.value}px`,
}))

function goBack() {
  const hasHistory = Boolean((window.history.state as { back?: string } | null)?.back)
  if (hasHistory) router.back()
  else void router.push('/strategies')
}

function selectSidebarView(view: SidebarView) {
  if (sidebarOpen.value && sidebarView.value === view) {
    sidebarOpen.value = false
  } else {
    sidebarView.value = view
    sidebarOpen.value = true
  }
}

function toggleRightPanel() {
  rightOpen.value = !rightOpen.value
}

function toggleBottomPanel() {
  bottomOpen.value = !bottomOpen.value
  if (!bottomOpen.value) bottomMaximized.value = false
}

function toggleWordWrap() {
  wordWrap.value = wordWrap.value === 'on' ? 'off' : 'on'
}

function toggleMinimap() {
  minimap.value = !minimap.value
}

function adjustFontSize(delta: number) {
  fontSize.value = Math.min(22, Math.max(11, fontSize.value + delta))
}

function toggleFullscreen() {
  fullscreen.value = !fullscreen.value
}

function appendLog(lines: string[]) {
  outputLogs.value = [...outputLogs.value, ...lines].slice(-400)
}

async function loadWorkspace() {
  workspaceLoading.value = true
  try {
    workspace.value = await strategyApi.workspace(props.id)
  } catch (error) {
    workspace.value = null
    ElMessage.warning((error as { message?: string }).message ?? '策略目录读取失败')
  } finally {
    workspaceLoading.value = false
  }
}

function ensureTab(tab: IdeTab) {
  const existing = tabs.value.find((item) => item.id === tab.id)
  if (!existing) {
    tabs.value.push(tab)
  }
  activeTabId.value = tab.id
}

/** 打开目录树文件（多标签模式） */
async function openFile(path: string) {
  if (path === 'strategy.py') {
    activeTabId.value = 'strategy.py'
    return
  }

  const label = path.includes('/') ? path.slice(path.lastIndexOf('/') + 1) : path
  const existing = tabs.value.find((item) => item.id === path)
  if (existing && fileContentCache.value[path]) {
    activeTabId.value = existing.id
    return
  }

  fileLoading.value = true
  try {
    const content = await strategyApi.workspaceFile(props.id, path)
    fileContentCache.value = { ...fileContentCache.value, [path]: content }
    ensureTab({
      id: path,
      path,
      label,
      kind: 'code',
      readonly: !content.editable,
      language: content.language || resolveMonacoLanguage(path),
    })
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '文件读取失败')
  } finally {
    fileLoading.value = false
  }
}

/** 在只读标签页中查看某个历史版本 */
function openVersionSnapshot(versionNo: number) {
  const version = strategy.value?.versions.find((item) => item.version_no === versionNo)
  if (!version) return
  const path = `versions/v${versionNo}.py`
  fileContentCache.value = {
    ...fileContentCache.value,
    [path]: {
      path,
      content: version.code,
      language: 'python',
      editable: false,
      truncated: false,
      size: version.code.length,
      updated_at: version.created_at,
    },
  }
  ensureTab({
    id: path,
    path,
    label: `v${versionNo}.py`,
    kind: 'code',
    readonly: true,
    language: 'python',
  })
}

/** 打开 Diff 对比标签页（指定历史版本 vs 当前 strategy.py） */
function openVersionDiff(versionNo: number) {
  const version = strategy.value?.versions.find((item) => item.version_no === versionNo)
  if (!version) {
    ElMessage.warning(`未找到 v${versionNo} 的历史代码`)
    return
  }
  const tabId = `diff:v${versionNo}`
  diffOriginalCache.value = { ...diffOriginalCache.value, [tabId]: version.code }
  ensureTab({
    id: tabId,
    path: 'strategy.py',
    label: `v${versionNo} ↔ strategy.py`,
    kind: 'diff',
    readonly: false,
    language: 'python',
    diffVersion: versionNo,
    diffOriginalLabel: `v${versionNo}（${dateTimeShort(version.created_at)}）`,
  })
}

/** 快捷对比已保存最新版本 vs 当前工作区代码 */
function openSavedDiff() {
  const latest = strategy.value?.latest_version ?? 1
  if (dirty.value) {
    const tabId = 'diff:saved'
    diffOriginalCache.value = { ...diffOriginalCache.value, [tabId]: strategy.value?.code ?? '' }
    ensureTab({
      id: tabId,
      path: 'strategy.py',
      label: `v${latest} (已保存) ↔ 编辑中`,
      kind: 'diff',
      readonly: false,
      language: 'python',
      diffVersion: null,
      diffOriginalLabel: `已保存 v${latest}`,
    })
    return
  }
  // 如果没有未保存更改，优先对比上一个历史版本
  const prev = versions.value.find((v) => v.version_no !== latest) ?? versions.value[0]
  if (prev) {
    openVersionDiff(prev.version_no)
  } else {
    ElMessage.info('当前暂无可对比的更改或历史版本')
  }
}

function closeTab(id: string) {
  const index = tabs.value.findIndex((item) => item.id === id)
  if (index < 0 || tabs.value[index].pinned) return
  tabs.value.splice(index, 1)
  if (activeTabId.value === id) {
    const next = tabs.value[Math.max(0, index - 1)] ?? tabs.value[0]
    activeTabId.value = next?.id ?? 'strategy.py'
  }
}

function jumpToCodePosition(line: number, column = 1) {
  if (activeTab.value?.path !== 'strategy.py') {
    activeTabId.value = 'strategy.py'
  }
  window.setTimeout(() => {
    editorRef.value?.revealPosition(line, column)
  }, 20)
}

async function openInExternalEditor() {
  try {
    const result = await strategyApi.openWorkspace(props.id, {
      editor: workspace.value?.default_editor ?? 'auto',
    })
    if (result.ok) {
      ElMessage.success(result.message || `已用 ${result.label} 打开`)
    } else {
      ElMessage.warning(result.message || `未能打开（${result.label}）`)
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '打开外部编辑器失败')
  }
}

async function load() {
  const detail = await store.loadDetail(props.id)
  code.value = detail.code
  params.value = { ...detail.params }
  specs.value = detail.param_specs
  if (detail.param_specs.length) {
    for (const spec of detail.param_specs) {
      if (params.value[spec.name] === undefined) params.value[spec.name] = spec.default
    }
  }
  scheduleAnalysis(true)
}

function applyAnalysis(result: StrategyAnalyzeResponse) {
  analysisDiagnostics.value = result.diagnostics
  specs.value = result.param_specs
  for (const spec of specs.value) {
    if (params.value[spec.name] === undefined) params.value[spec.name] = spec.default
  }
}

async function runAnalysis(): Promise<StrategyAnalyzeResponse | null> {
  const requestId = ++analysisRequestId
  analyzing.value = true
  try {
    const result = await strategyApi.analyze(code.value)
    if (requestId === analysisRequestId) applyAnalysis(result)
    return requestId === analysisRequestId ? result : null
  } catch (error) {
    if (requestId === analysisRequestId) {
      analysisDiagnostics.value = [
        {
          line: 1,
          column: 1,
          severity: 'error',
          source: 'network',
          code: 'analysis-failed',
          message: (error as { message?: string }).message ?? '代码分析失败',
        },
      ]
    }
    return null
  } finally {
    if (requestId === analysisRequestId) analyzing.value = false
  }
}

function scheduleAnalysis(immediate = false) {
  if (analysisTimer !== null) window.clearTimeout(analysisTimer)
  analysisTimer = window.setTimeout(
    () => {
      analysisTimer = null
      void runAnalysis()
    },
    immediate ? 0 : 650,
  )
}

async function validate() {
  const result = await runAnalysis()
  if (!result) return
  const errors = result.diagnostics.filter((item) => item.severity === 'error')
  if (errors.length) {
    bottomOpen.value = true
    bottomTab.value = 'problems'
    ElMessage.error(errors[0].message)
    return
  }
  analyzing.value = true
  try {
    specs.value = await strategyApi.validate(code.value)
    for (const spec of specs.value) {
      if (params.value[spec.name] === undefined) params.value[spec.name] = spec.default
    }
    analysisDiagnostics.value = result.diagnostics.filter((item) => item.source !== 'runtime')
    ElMessage.success(`代码校验通过，识别到 ${specs.value.length} 个参数`)
  } catch (error) {
    const message = (error as { message?: string }).message ?? '校验失败'
    analysisDiagnostics.value = [
      ...result.diagnostics,
      {
        line: 1,
        column: 1,
        severity: 'error',
        source: 'runtime',
        code: 'runtime-validation',
        message,
      },
    ]
    bottomOpen.value = true
    bottomTab.value = 'problems'
    ElMessage.error(message)
  } finally {
    analyzing.value = false
  }
}

async function runDebug(persist = false) {
  running.value = true
  const stamp = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  appendLog([`[${stamp}] 开始运行调试（${marketMeta.value || '--'}）${persist ? ' · 完成后保存版本' : ''}...`])
  try {
    const result = await strategyApi.debug(props.id, {
      code: code.value,
      params: params.value,
      market: strategy.value?.market,
      symbol: strategy.value?.symbol,
      period: strategy.value?.period,
      limit: 400,
      preview_bars: 120,
      persist,
    })
    debugResult.value = result
    if (result.param_specs?.length) specs.value = result.param_specs
    bottomOpen.value = true
    if (result.ok) {
      const ret = ((result.metrics?.total_return ?? 0) * 100).toFixed(2)
      const bars = result.metrics?.bars ?? 0
      const changes = result.metrics?.signal_changes ?? result.signals?.length ?? 0
      appendLog([
        `[${stamp}] 调试成功：${result.message}（耗时 ${(result.elapsed_ms ?? 0).toFixed(1)} ms）`,
        `[${stamp}] 指标摘要：K线 ${bars} 根 · 信号变更 ${changes} 次 · 预览收益 ${ret}%`,
      ])
      bottomTab.value = 'preview'
      ElMessage.success(result.message)
      if (persist) {
        await load()
        await loadWorkspace()
      }
    } else {
      appendLog([
        `[ERR] ${result.message}`,
        ...(result.errors ?? []).map((line) => `[ERR] ${line}`),
      ])
      bottomTab.value = 'output'
      ElMessage.error(result.message)
    }
  } catch (error) {
    const message = (error as { message?: string }).message ?? '调试失败'
    appendLog([`[ERR] ${message}`])
    bottomOpen.value = true
    bottomTab.value = 'output'
    ElMessage.error(message)
  } finally {
    running.value = false
  }
}

async function saveVersion() {
  saving.value = true
  try {
    await store.saveVersion(props.id, {
      code: code.value,
      params: params.value,
      note: `IDE 保存 ${new Date().toLocaleString('zh-CN')}`,
    })
    ElMessage.success('新版本已保存（strategy.py 已同步到策略目录）')
    // 同步清理已保存 diff 缓存
    if (diffOriginalCache.value['diff:saved'] !== undefined) {
      diffOriginalCache.value = { ...diffOriginalCache.value, 'diff:saved': code.value }
    }
    await load()
    await loadWorkspace()
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '保存失败')
  } finally {
    saving.value = false
  }
}

async function toggleStatus() {
  const detail = strategy.value
  if (!detail) return
  try {
    const action = detail.status === 'running' ? 'stop' : 'start'
    await store.action(props.id, action)
    ElMessage.success(action === 'start' ? '策略已启动' : '策略已停止')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '操作失败')
  }
}

async function rollback(versionNo: number) {
  try {
    await ElMessageBox.confirm(`确认回滚到 v${versionNo}？回滚会生成一个新版本。`, '回滚确认', {
      type: 'warning',
    })
    await store.rollback(props.id, versionNo)
    ElMessage.success(`已回滚到 v${versionNo}`)
    activeTabId.value = 'strategy.py'
    await load()
    await loadWorkspace()
  } catch (error) {
    if (error !== 'cancel') ElMessage.error((error as { message?: string }).message ?? '回滚失败')
  }
}

function gotoBacktest() {
  void router.push({ path: '/backtests', query: { strategy_id: String(props.id) } })
}

function onWorkbenchKeydown(event: KeyboardEvent): void {
  const mod = event.ctrlKey || event.metaKey
  const key = event.key.toLowerCase()

  if (mod && key === 'b') {
    event.preventDefault()
    sidebarOpen.value = !sidebarOpen.value
    return
  }
  if (mod && key === 'j') {
    event.preventDefault()
    toggleBottomPanel()
    return
  }
  if (event.altKey && !mod && key === 'z') {
    event.preventDefault()
    toggleWordWrap()
    return
  }
  if (event.key === 'Escape' && fullscreen.value) {
    const target = event.target as HTMLElement | null
    if (!target?.closest('.find-widget, .quick-input-widget')) {
      fullscreen.value = false
    }
    return
  }
  if (!mod) return
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select') && !target.closest('.monaco-editor')) {
    return
  }
  if (key === 's') {
    event.preventDefault()
    void saveVersion()
  } else if (event.key === 'Enter') {
    event.preventDefault()
    void runDebug(false)
  }
}

watch(code, () => scheduleAnalysis())
watch(sidebarOpen, (v) => writeWorkspace('ide.sidebarOpen', v))
watch(rightOpen, (v) => writeWorkspace('ide.rightOpen', v))
watch(bottomOpen, (v) => writeWorkspace('ide.bottomOpen', v))
watch(minimap, (v) => writeWorkspace('ide.minimap', v))
watch(wordWrap, (v) => writeWorkspace('ide.wordWrap', v))
watch(fontSize, (v) => writeWorkspace('ide.fontSize', v))
watch(renderSideBySide, (v) => writeWorkspace('ide.diffSideBySide', v))

onMounted(async () => {
  releasePageRefresh = registerPageRefresh(async () => {
    if (dirty.value) throw new Error('策略代码有未保存改动，请先保存')
    await load()
    await loadWorkspace()
  })
  window.addEventListener('keydown', onWorkbenchKeydown)
  await load()
  await loadWorkspace()
})

onBeforeUnmount(() => {
  releasePageRefresh?.()
  window.removeEventListener('keydown', onWorkbenchKeydown)
  analysisRequestId += 1
  if (analysisTimer !== null) window.clearTimeout(analysisTimer)
})
</script>

<template>
  <div
    class="ide-workbench"
    :class="{ fullscreen }"
    :style="workbenchGridStyle"
    v-loading="store.loading && !strategy"
  >
    <!-- 顶部紧凑 IDE 命令栏 -->
    <header class="ide-topbar">
      <div class="tb-left">
        <button type="button" class="back-btn" title="返回策略管理" @click="goBack">
          <el-icon :size="15"><ArrowLeft /></el-icon>
          <span>返回</span>
        </button>

        <span class="tb-sep" />

        <h2 class="strategy-title" :title="strategy?.name">
          {{ strategy?.name ?? '策略 IDE' }}
        </h2>

        <span v-if="marketMeta" class="meta-pill mono">{{ marketMeta }}</span>

        <el-tag size="small" effect="dark" :type="statusTone">{{ statusText }}</el-tag>
        <el-tag size="small" effect="plain" class="mono">v{{ strategy?.latest_version ?? 1 }}</el-tag>
        <el-tag v-if="dirty" size="small" type="warning" effect="plain">未保存</el-tag>
      </div>

      <div class="tb-right">
        <el-button
          size="small"
          type="primary"
          :loading="running"
          title="运行调试（Ctrl+Enter）"
          @click="runDebug(false)"
        >
          <el-icon><VideoPlay /></el-icon>运行调试
        </el-button>

        <el-button
          size="small"
          :type="dirty ? 'warning' : 'default'"
          :plain="dirty"
          :loading="saving"
          title="保存为新版本（Ctrl+S）"
          @click="saveVersion"
        >
          <el-icon><Finished /></el-icon>保存版本
        </el-button>

        <el-button size="small" plain :loading="analyzing" @click="validate">
          <el-icon><Select /></el-icon>校验
        </el-button>

        <el-button size="small" plain @click="toggleStatus">
          <el-icon>
            <VideoPause v-if="strategy?.status === 'running'" />
            <CaretRight v-else />
          </el-icon>
          {{ strategy?.status === 'running' ? '停止' : '启动' }}
        </el-button>

        <el-button size="small" type="success" plain @click="gotoBacktest">
          <el-icon><Histogram /></el-icon>回测
        </el-button>

        <span class="tb-sep" />

        <!-- VS Code 风格布局切换按钮组 -->
        <div class="layout-toggles" role="group" aria-label="布局切换">
          <button
            type="button"
            class="layout-btn"
            :class="{ active: sidebarOpen }"
            title="切换左侧栏（Ctrl+B）"
            aria-label="切换左侧栏"
            @click="sidebarOpen = !sidebarOpen"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <rect x="1.5" y="2.5" width="13" height="11" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.2" />
              <rect x="1.5" y="2.5" width="4.2" height="11" rx="1" fill="currentColor" :opacity="sidebarOpen ? 0.85 : 0.2" />
            </svg>
          </button>

          <button
            type="button"
            class="layout-btn"
            :class="{ active: bottomOpen }"
            title="切换底部面板（Ctrl+J）"
            aria-label="切换底部面板"
            @click="toggleBottomPanel"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <rect x="1.5" y="2.5" width="13" height="11" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.2" />
              <rect x="1.5" y="9.2" width="13" height="4.3" rx="0.8" fill="currentColor" :opacity="bottomOpen ? 0.85 : 0.2" />
            </svg>
          </button>

          <button
            type="button"
            class="layout-btn"
            :class="{ active: rightOpen }"
            title="切换右侧参数栏"
            aria-label="切换右侧参数栏"
            @click="toggleRightPanel"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <rect x="1.5" y="2.5" width="13" height="11" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.2" />
              <rect x="10.3" y="2.5" width="4.2" height="11" rx="1" fill="currentColor" :opacity="rightOpen ? 0.85 : 0.2" />
            </svg>
          </button>

          <button
            type="button"
            class="layout-btn"
            :class="{ active: fullscreen }"
            :title="fullscreen ? '退出全屏专注模式（Esc）' : '全屏专注模式'"
            aria-label="切换全屏专注模式"
            @click="toggleFullscreen"
          >
            <el-icon :size="14"><FullScreen /></el-icon>
          </button>
        </div>
      </div>
    </header>

    <!-- 主工作区：活动栏 | 主侧栏 | 编辑区+底部面板 | 右侧参数检查器 -->
    <div class="ide-body">
      <IdeActivityBar
        :active-view="sidebarView"
        :sidebar-open="sidebarOpen"
        :right-open="rightOpen"
        :bottom-open="bottomOpen"
        :error-count="analysisErrors"
        :version-count="versions.length"
        :outline-count="outlineSymbols.length"
        :dirty="dirty"
        :default-editor-label="defaultEditorLabel"
        @select-view="selectSidebarView"
        @toggle-right="toggleRightPanel"
        @toggle-bottom="toggleBottomPanel"
        @open-external="openInExternalEditor"
      />

      <!-- 左侧主侧栏 -->
      <aside v-if="sidebarOpen" id="ide-primary-sidebar" class="ide-sidebar">
        <StrategyExplorer
          v-if="sidebarView === 'explorer'"
          :workspace="workspace"
          :loading="workspaceLoading"
          :active="activeExplorerPath"
          compact
          @open="openFile"
          @diff-version="openVersionDiff"
          @refresh="loadWorkspace"
        />
        <IdeOutlinePanel
          v-else-if="sidebarView === 'outline'"
          :symbols="outlineSymbols"
          :active-line="cursor.line"
          file-name="strategy.py"
          @jump="jumpToCodePosition"
        />
        <IdeHistoryPanel
          v-else
          :versions="versions"
          :latest-version="strategy?.latest_version ?? 1"
          :dirty="dirty"
          :active-diff-version="activeTab?.diffVersion ?? null"
          @diff="openVersionDiff"
          @diff-saved="openSavedDiff"
          @view="openVersionSnapshot"
          @rollback="rollback"
        />
      </aside>

      <ResizableDivider
        v-if="sidebarOpen"
        v-model="leftWidth"
        :min="200"
        :max="380"
        edge="left"
        label="调整左侧栏宽度"
        storage-key="layout.strategyLeft"
        :default-value="252"
        aria-controls="ide-primary-sidebar"
      />

      <!-- 中央列：编辑器 + 底部面板 -->
      <div class="ide-center">
        <div class="ide-editor-group" v-loading="fileLoading">
          <IdeEditorTabs
            :tabs="tabs"
            :active-tab-id="activeTabId"
            :dirty="dirty"
            :workspace-dir="workspace?.directory ?? ''"
            :active-symbol="activeSymbol"
            :word-wrap="wordWrap"
            :minimap="minimap"
            :font-size="fontSize"
            :render-side-by-side="renderSideBySide"
            :is-diff-mode="isDiffMode"
            :can-rollback-version="
              activeTab?.diffVersion && activeTab.diffVersion !== strategy?.latest_version
                ? activeTab.diffVersion
                : null
            "
            @select="(id) => (activeTabId = id)"
            @close="closeTab"
            @toggle-wrap="toggleWordWrap"
            @toggle-minimap="toggleMinimap"
            @font-delta="adjustFontSize"
            @trigger-find="editorRef?.triggerAction('actions.find')"
            @trigger-command="editorRef?.triggerAction('editor.action.quickCommand')"
            @toggle-diff-saved="openSavedDiff"
            @toggle-side-by-side="renderSideBySide = !renderSideBySide"
            @rollback="rollback"
          />

          <div class="editor-stage">
            <StrategyCodeEditor
              ref="editorRef"
              v-model="activeEditorValue"
              :file-key="activeTab?.id ?? 'strategy.py'"
              :mode="isDiffMode ? 'diff' : 'code'"
              :original-value="activeDiffOriginal"
              :render-side-by-side="renderSideBySide"
              :language="activeEditorLanguage"
              :readonly="activeTab?.readonly ?? false"
              :diagnostics="isEditingMain || isDiffMode ? analysisDiagnostics : []"
              :minimap="minimap"
              :word-wrap="wordWrap"
              :font-size="fontSize"
              height="100%"
              @cursor-change="(state) => (cursor = state)"
              @save="saveVersion"
              @debug="runDebug(false)"
            />
          </div>
        </div>

        <ResizableDivider
          v-if="bottomOpen && !bottomMaximized"
          v-model="bottomHeight"
          :min="140"
          :max="480"
          orientation="horizontal"
          edge="bottom"
          label="调整底部面板高度"
          storage-key="layout.strategyBottom"
          :default-value="240"
          aria-controls="ide-bottom-panel"
        />

        <div v-if="bottomOpen" id="ide-bottom-panel" class="ide-bottom-wrap">
          <IdeBottomPanel
            v-model:active-tab="bottomTab"
            :maximized="bottomMaximized"
            :diagnostics="analysisDiagnostics"
            :running="running"
            :debug-result="debugResult"
            :equity-preview="equityPreview"
            :output-logs="outputLogs"
            @toggle-maximize="bottomMaximized = !bottomMaximized"
            @close="toggleBottomPanel"
            @jump-diagnostic="jumpToCodePosition"
            @run-debug="runDebug(false)"
            @clear-output="outputLogs = []"
          />
        </div>
      </div>

      <ResizableDivider
        v-if="rightOpen"
        v-model="rightWidth"
        :min="260"
        :max="460"
        edge="right"
        label="调整右侧参数栏宽度"
        storage-key="layout.strategyRight"
        :default-value="320"
        aria-controls="ide-inspector"
      />

      <!-- 右侧辅助栏：策略参数与调试操作 -->
      <aside v-if="rightOpen" id="ide-inspector" class="ide-inspector">
        <div class="inspector-head">
          <span class="inspector-title">参数配置</span>
          <span class="inspector-count mono">{{ specs.length }} 项</span>
          <button
            type="button"
            class="close-inspector"
            title="收起参数栏"
            aria-label="收起参数栏"
            @click="rightOpen = false"
          >
            <el-icon :size="13"><Close /></el-icon>
          </button>
        </div>

        <div class="inspector-body">
          <ParamForm v-model="params" :specs="specs" />
        </div>

        <div class="inspector-footer">
          <el-button size="small" plain @click="params = {}">恢复默认</el-button>
          <el-button size="small" type="primary" plain :loading="running" @click="runDebug(true)">
            调试并保存版本
          </el-button>
        </div>
      </aside>
    </div>

    <!-- 底部 VS Code 状态栏 -->
    <IdeStatusBar
      :version-no="strategy?.latest_version ?? 1"
      :dirty="dirty"
      :error-count="analysisErrors"
      :warning-count="analysisWarnings"
      :analyzing="analyzing"
      :running="running"
      :market-meta="marketMeta"
      :cursor="cursor"
      :language-label="activeLanguageLabel"
      :word-wrap="wordWrap"
      :minimap="minimap"
      :default-editor-label="defaultEditorLabel"
      @open-problems="
        () => {
          bottomOpen = true
          bottomTab = 'problems'
        }
      "
      @goto-line="editorRef?.triggerAction('editor.action.gotoLine')"
      @toggle-wrap="toggleWordWrap"
      @toggle-minimap="toggleMinimap"
      @open-external="openInExternalEditor"
    />
  </div>
</template>

<style scoped>
.ide-workbench {
  display: flex;
  height: 100%;
  min-height: 540px;
  min-width: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--qp-panel);
}

.ide-workbench.fullscreen {
  position: fixed;
  inset: 0;
  z-index: 2000;
  height: 100dvh;
}

/* 顶部紧凑命令栏 */
.ide-topbar {
  display: flex;
  min-height: 40px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 10px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
  flex-wrap: nowrap;
  overflow: hidden;
}

.tb-left,
.tb-right {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.tb-left {
  flex: 1 1 auto;
  overflow: hidden;
}

.tb-right {
  flex: 0 0 auto;
  flex-wrap: nowrap;
}

.back-btn {
  display: inline-flex;
  height: 26px;
  align-items: center;
  gap: 4px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--qp-radius-xs);
  background: transparent;
  color: var(--qp-muted);
  font-size: 12.5px;
  cursor: pointer;
}

.back-btn:hover {
  background: var(--qp-panel-3);
  color: var(--qp-text);
}

.tb-sep {
  width: 1px;
  height: 16px;
  background: var(--qp-border);
  flex: 0 0 auto;
}

.strategy-title {
  margin: 0;
  overflow: hidden;
  color: var(--qp-text);
  font-size: 14px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta-pill {
  padding: 1px 7px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-panel);
  color: var(--qp-muted);
  font-size: 11px;
  white-space: nowrap;
}

.layout-toggles {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.layout-btn {
  display: inline-flex;
  width: 26px;
  height: 26px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: var(--qp-radius-xs);
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
}

.layout-btn svg {
  width: 15px;
  height: 15px;
}

.layout-btn:hover {
  background: var(--qp-panel-3);
  color: var(--qp-text);
}

.layout-btn.active {
  color: var(--qp-accent-text);
  background: var(--qp-accent-bg);
}

/* 主工作区 */
.ide-body {
  position: relative;
  display: flex;
  min-height: 0;
  min-width: 0;
  flex: 1;
  overflow: hidden;
}

.ide-sidebar {
  width: var(--ide-left-width, 252px);
  flex: 0 0 var(--ide-left-width, 252px);
  min-height: 0;
  overflow: hidden;
  background: var(--qp-panel-3);
}

.ide-center {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  overflow: hidden;
  background: var(--qp-panel);
}

.ide-editor-group {
  display: flex;
  min-width: 0;
  min-height: 140px;
  flex: 1;
  flex-direction: column;
  overflow: hidden;
}

.editor-stage {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
  overflow: hidden;
}

.ide-bottom-wrap {
  height: var(--ide-bottom-height, 240px);
  flex: 0 0 var(--ide-bottom-height, 240px);
  min-height: 0;
  overflow: hidden;
  border-top: 1px solid var(--qp-border);
}

/* 右侧参数检查器 */
.ide-inspector {
  display: flex;
  width: var(--ide-right-width, 320px);
  flex: 0 0 var(--ide-right-width, 320px);
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--qp-panel-3);
}

.inspector-head {
  display: flex;
  height: 35px;
  flex: 0 0 35px;
  align-items: center;
  gap: 8px;
  padding: 0 10px 0 12px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
}

.inspector-title {
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.inspector-count {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.close-inspector {
  display: inline-flex;
  width: 22px;
  height: 22px;
  margin-left: auto;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: var(--qp-radius-xs);
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
}

.close-inspector:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.inspector-body {
  min-height: 0;
  flex: 1;
  overflow: auto;
  padding: 12px;
}

.inspector-footer {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-top: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
}

@media (max-width: 1260px) {
  .meta-pill {
    display: none;
  }
}

@media (max-width: 1020px) {
  .ide-topbar {
    flex-wrap: wrap;
  }

  .ide-inspector {
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    z-index: 30;
    width: min(320px, 84vw);
    border-left: 1px solid var(--qp-border-strong);
    box-shadow: var(--qp-shadow);
  }
}

@media (max-width: 820px) {
  .ide-sidebar {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 44px;
    z-index: 30;
    width: min(260px, 76vw);
    border-right: 1px solid var(--qp-border-strong);
    box-shadow: var(--qp-shadow);
  }
}
</style>
