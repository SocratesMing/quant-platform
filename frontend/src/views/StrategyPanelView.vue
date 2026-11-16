<script setup lang="ts">
/**
 * 策略面板：开发 / 调试单个策略的工作台。
 *
 * 排版分三段，避免把控件都挤在一行：
 * 1. 页头（DetailHeader）：策略名 + 市场 / 标的 / 周期 + 版本与状态标签 + 操作按钮；
 * 2. 工作区三栏：策略目录（sticky）| 代码编辑器（自适应）| 参数配置 + 运行监控；
 * 3. 预览区：调试指标 + 净值曲线 + 最近信号。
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
import DetailHeader from '@/components/DetailHeader.vue'
import StrategyCodeEditor from '@/components/StrategyCodeEditor.vue'
import StrategyExplorer from '@/components/StrategyExplorer.vue'
import ParamForm from '@/components/ParamForm.vue'
import RunMonitor from '@/components/RunMonitor.vue'
import MetricCard from '@/components/MetricCard.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import ResizableDivider from '@/components/ResizableDivider.vue'
import { barTime, dateTimeShort } from '@/utils/format'
import { readPanelWidth } from '@/utils/workspaceStorage'

const props = defineProps<{ id: number }>()
const router = useRouter()
const store = useStrategyStore()

const code = ref('')
const params = ref<Record<string, unknown>>({})
const specs = ref<ParamSpec[]>([])
const debugResult = ref<DebugResult | null>(null)
const running = ref(false)
const saving = ref(false)
const previewVersion = ref<number | null>(null)
const previewCode = ref('')
/** 策略工作目录（左侧目录树） */
const workspace = ref<StrategyWorkspace | null>(null)
const workspaceLoading = ref(false)
const activeFile = ref('strategy.py')
/** 目录树里打开的只读文件预览 */
const previewFile = ref<StrategyFileContent | null>(null)
const previewLoading = ref(false)
const analysisDiagnostics = ref<StrategyDiagnostic[]>([])
const analyzing = ref(false)
const strategyLeftWidth = ref(readPanelWidth('layout.strategyLeft', 280, 220, 360))
const strategyRightWidth = ref(readPanelWidth('layout.strategyRight', 380, 300, 480))
let analysisTimer: number | null = null
let analysisRequestId = 0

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
const signals = computed(() => debugResult.value?.signals ?? [])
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
const strategyGridStyle = computed(() => ({
  '--strategy-left-width': `${strategyLeftWidth.value}px`,
  '--strategy-right-width': `${strategyRightWidth.value}px`,
}))
const metaLine = computed(() => {
  const detail = strategy.value
  if (!detail) return ''
  return [
    markets[detail.market] ?? detail.market,
    detail.symbol,
    periods[detail.period] ?? detail.period,
    detail.run_count ? `已回测 ${detail.run_count} 次` : '',
    detail.updated_at ? `更新于 ${dateTimeShort(detail.updated_at)}` : '',
  ]
    .filter(Boolean)
    .join(' · ')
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

function tone(value: number | undefined): 'up' | 'down' | 'default' {
  if (!value) return 'default'
  return value > 0 ? 'up' : 'down'
}

function pct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(2)}%`
}

async function loadWorkspace() {
  workspaceLoading.value = true
  try {
    workspace.value = await strategyApi.workspace(props.id)
    if (!activeFile.value) activeFile.value = 'strategy.py'
  } catch (error) {
    workspace.value = null
    ElMessage.warning((error as { message?: string }).message ?? '策略目录读取失败')
  } finally {
    workspaceLoading.value = false
  }
}

/** 打开目录树里的文件：strategy.py 进主编辑器，其余进只读预览。 */
async function openFile(path: string) {
  activeFile.value = path
  if (path === 'strategy.py') {
    previewFile.value = null
    previewVersion.value = null
    return
  }
  previewLoading.value = true
  try {
    previewFile.value = await strategyApi.workspaceFile(props.id, path)
    const matched = /^versions\/v(\d+)\.py$/.exec(path)
    if (matched) {
      previewVersion.value = Number(matched[1])
      previewCode.value = previewFile.value.content
    } else {
      previewVersion.value = null
    }
  } catch (error) {
    previewFile.value = null
    ElMessage.error((error as { message?: string }).message ?? '文件读取失败')
  } finally {
    previewLoading.value = false
  }
}

function closePreview() {
  previewFile.value = null
  previewVersion.value = null
  activeFile.value = 'strategy.py'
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
    ElMessage.error(message)
  } finally {
    analyzing.value = false
  }
}

async function runDebug(persist = false) {
  running.value = true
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
    if (result.ok) {
      ElMessage.success(result.message)
      if (persist) {
        // persist 会在策略目录里追加 logs/debug.log，顺带刷新左侧目录树
        await load()
        await loadWorkspace()
      }
    } else {
      ElMessage.error(result.message)
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '调试失败')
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
      note: `面板保存 ${new Date().toLocaleString('zh-CN')}`,
    })
    ElMessage.success('新版本已保存（strategy.py 已同步到策略目录）')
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

async function viewVersion(versionNo: number) {
  const version = strategy.value?.versions.find((item) => item.version_no === versionNo)
  if (!version) return
  previewVersion.value = versionNo
  previewCode.value = version.code
  previewFile.value = null
  // 目录里如果有对应快照文件，就把它标成当前项，方便右键去磁盘上看
  activeFile.value = `versions/v${versionNo}.py`
}

async function rollback(versionNo: number) {
  try {
    await ElMessageBox.confirm(`确认回滚到 v${versionNo}？回滚会生成一个新版本。`, '回滚确认', {
      type: 'warning',
    })
    await store.rollback(props.id, versionNo)
    ElMessage.success(`已回滚到 v${versionNo}`)
    previewVersion.value = null
    previewFile.value = null
    activeFile.value = 'strategy.py'
    await load()
    await loadWorkspace()
  } catch (error) {
    if (error !== 'cancel') ElMessage.error((error as { message?: string }).message ?? '回滚失败')
  }
}

function gotoBacktest() {
  void router.push({ path: '/backtests', query: { strategy_id: String(props.id) } })
}

function onEditorShortcut(event: KeyboardEvent): void {
  if (!(event.ctrlKey || event.metaKey) || previewFile.value || previewVersion.value) return
  const target = event.target as HTMLElement | null
  if (
    target?.closest('input, textarea, select')
    && !target.closest('.monaco-editor')
  ) {
    return
  }
  if (event.key.toLowerCase() === 's') {
    event.preventDefault()
    void saveVersion()
  } else if (event.key === 'Enter') {
    event.preventDefault()
    void runDebug(false)
  }
}

watch(code, () => scheduleAnalysis())

onMounted(async () => {
  window.addEventListener('keydown', onEditorShortcut)
  await load()
  await loadWorkspace()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onEditorShortcut)
  analysisRequestId += 1
  if (analysisTimer !== null) window.clearTimeout(analysisTimer)
})
</script>

<template>
  <div class="panel page-stack" v-loading="store.loading && !strategy">
    <DetailHeader
      :title="strategy?.name ?? '策略面板'"
      :subtitle="metaLine"
      tag="策略面板"
      back="/strategies"
    >
      <template #tags>
        <el-tag size="small" effect="dark" :type="statusTone">{{ statusText }}</el-tag>
        <el-tag size="small" effect="plain">v{{ strategy?.latest_version ?? 1 }}</el-tag>
      </template>

      <el-dropdown trigger="click" @command="(value: number) => viewVersion(value)">
        <el-button>
          <el-icon><Clock /></el-icon>版本历史
          <el-icon class="caret"><ArrowDown /></el-icon>
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="version in versions" :key="version.version_no" :command="version.version_no">
              <span class="version-row">
                <span class="mono">v{{ version.version_no }}</span>
                <span class="version-note">{{ version.note || '未填写说明' }}</span>
                <span class="version-time">{{ dateTimeShort(version.created_at) }}</span>
              </span>
            </el-dropdown-item>
            <el-dropdown-item v-if="!versions.length" disabled>暂无版本记录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>

      <el-button v-if="previewVersion" type="warning" plain @click="rollback(previewVersion)">
        <el-icon><RefreshLeft /></el-icon>回滚到 v{{ previewVersion }}
      </el-button>

      <el-button plain @click="toggleStatus">
        <el-icon>
          <VideoPause v-if="strategy?.status === 'running'" />
          <CaretRight v-else />
        </el-icon>
        {{ strategy?.status === 'running' ? '停止' : '启动' }}
      </el-button>

      <el-button :loading="saving" @click="saveVersion">
        <el-icon><Finished /></el-icon>保存新版本
      </el-button>

      <el-button :loading="running" type="primary" @click="runDebug(false)">
        <el-icon><VideoPlay /></el-icon>运行调试
      </el-button>

      <el-button type="success" plain @click="gotoBacktest">
        <el-icon><Histogram /></el-icon>开始回测
      </el-button>
    </DetailHeader>

    <div class="columns" :style="strategyGridStyle">
      <el-card id="strategy-explorer" shadow="never" class="explorer-card">
        <template #header>
          <div class="card-head">
            <span class="section-title"><el-icon><FolderOpened /></el-icon>策略目录</span>
            <el-tooltip :content="workspace?.root ?? '策略目录暂不可用'" placement="top">
              <span class="path mono">{{ workspace?.relative_root ?? '--' }}</span>
            </el-tooltip>
          </div>
        </template>
        <StrategyExplorer
          :workspace="workspace"
          :loading="workspaceLoading"
          :active="activeFile"
          @open="openFile"
          @refresh="loadWorkspace"
        />
      </el-card>

      <ResizableDivider
        v-model="strategyLeftWidth"
        :min="220"
        :max="360"
        edge="left"
        label="调整策略目录宽度"
        storage-key="layout.strategyLeft"
        :default-value="280"
        aria-controls="strategy-explorer"
      />

      <el-card shadow="never" class="code-card">
        <template #header>
          <div class="card-head">
            <span class="section-title"><el-icon><Document /></el-icon>策略代码 · Python</span>
            <div class="code-actions">
              <el-tag v-if="dirty" size="small" type="warning" effect="plain">未保存</el-tag>
              <el-tag v-if="previewFile || previewVersion" size="small" type="warning" effect="plain">
                {{ previewFile ? '只读预览 · 目录快照' : `正在查看 v${previewVersion}（只读）` }}
              </el-tag>
              <span v-else class="path mono">strategy.py</span>
              <el-tag size="small" type="info" effect="plain">TA-Lib 指标</el-tag>
              <el-tag v-if="analyzing" size="small" type="info" effect="plain">分析中…</el-tag>
              <el-tag
                v-else-if="!previewFile && !previewVersion && analysisErrors"
                size="small"
                type="danger"
                effect="plain"
              >
                {{ analysisErrors }} 个错误
              </el-tag>
              <el-tag
                v-else-if="!previewFile && !previewVersion && analysisWarnings"
                size="small"
                type="warning"
                effect="plain"
              >
                {{ analysisWarnings }} 个警告
              </el-tag>
              <el-tag
                v-else-if="!previewFile && !previewVersion"
                size="small"
                type="success"
                effect="plain"
              >
                分析通过
              </el-tag>
              <el-button v-if="previewFile || previewVersion" size="small" plain @click="closePreview">
                <el-icon><Back /></el-icon>回到 strategy.py
              </el-button>
              <el-button size="small" plain :loading="analyzing" @click="validate">
                <el-icon><Select /></el-icon>校验代码
              </el-button>
            </div>
          </div>
        </template>
        <StrategyCodeEditor
          v-if="previewFile"
          :model-value="previewFile.content"
          :language="previewFile.language === 'python' ? 'python' : 'text'"
          height="620px"
          readonly
        />
        <div v-if="!previewFile && !previewVersion" class="editor-shortcuts">
          <span>Ctrl/⌘ S 保存新版本</span>
          <span>Ctrl/⌘ Enter 运行调试</span>
        </div>
        <StrategyCodeEditor
          v-else-if="previewVersion"
          :model-value="previewCode"
          height="620px"
          readonly
        />
        <StrategyCodeEditor
          v-else
          v-model="code"
          height="620px"
          :diagnostics="analysisDiagnostics"
        />
        <div
          v-if="!previewFile && !previewVersion && analysisDiagnostics.length"
          class="analysis-issues"
        >
          <div
            v-for="(item, index) in analysisDiagnostics.slice(0, 6)"
            :key="`${item.source}-${item.code}-${index}`"
            class="analysis-issue"
            :class="item.severity"
          >
            <span class="analysis-location">L{{ item.line }}:{{ item.column }}</span>
            <span>{{ item.message }}</span>
          </div>
          <div v-if="analysisDiagnostics.length > 6" class="muted">
            另有 {{ analysisDiagnostics.length - 6 }} 条诊断，请悬停编辑器标记查看
          </div>
        </div>
      </el-card>

      <ResizableDivider
        v-model="strategyRightWidth"
        :min="300"
        :max="480"
        edge="right"
        label="调整参数与监控栏宽度"
        storage-key="layout.strategyRight"
        :default-value="380"
        aria-controls="strategy-rail"
      />

      <div id="strategy-rail" class="rail">
        <el-card shadow="never">
          <template #header>
            <div class="card-head">
              <span class="section-title"><el-icon><Operation /></el-icon>参数配置</span>
              <span class="muted">{{ specs.length }} 个参数</span>
            </div>
          </template>
          <ParamForm v-model="params" :specs="specs" />
          <div class="param-actions">
            <el-button plain @click="params = {}">恢复默认</el-button>
            <el-button type="primary" plain :loading="running" @click="runDebug(true)">
              调试并保存版本
            </el-button>
          </div>
        </el-card>

        <el-card shadow="never">
          <template #header>
            <div class="card-head">
              <span class="section-title"><el-icon><Monitor /></el-icon>运行监控</span>
              <span class="muted">
                {{ running ? '调试进行中…' : debugResult ? `最近一次 ${(debugResult.elapsed_ms ?? 0).toFixed(1)} ms` : '尚未运行' }}
              </span>
            </div>
          </template>
          <RunMonitor
            :running="running"
            :elapsed-ms="debugResult?.elapsed_ms ?? 0"
            :logs="debugResult?.errors ?? []"
            :error="debugResult && !debugResult.ok ? debugResult.message : ''"
            title="调试输出"
          />
        </el-card>
      </div>
    </div>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title"><el-icon><TrendCharts /></el-icon>信号与净值预览</span>
          <span class="muted">{{ debugResult?.message ?? '点击「运行调试」生成预览' }}</span>
        </div>
      </template>

      <div class="metric-grid">
        <MetricCard label="K 线数量" :value="debugResult?.metrics?.bars ?? 0" unit="根" />
        <MetricCard
          label="信号变更"
          :value="debugResult?.metrics?.signal_changes ?? signals.length"
          unit="次"
        />
        <MetricCard
          label="预览收益"
          :value="pct(debugResult?.metrics?.total_return)"
          :tone="tone(debugResult?.metrics?.total_return)"
        />
        <MetricCard
          label="末尾净值"
          :value="(debugResult?.metrics?.final_equity ?? 1).toFixed(4)"
          tone="accent"
        />
      </div>

      <div class="preview-body">
        <div class="preview-chart">
          <EquityCurveChart
            v-if="equityPreview.length"
            :equity="equityPreview"
            height="320px"
            :show-drawdown="false"
          />
          <el-empty v-else description="暂无预览数据，先点「运行调试」" :image-size="80" />
        </div>

        <div class="preview-signals">
          <div class="sub-head">
            <span>最近信号</span>
            <span class="muted">共 {{ signals.length }} 次</span>
          </div>
          <el-table v-if="signals.length" :data="signals.slice(-12).reverse()" size="small" height="300">
            <el-table-column label="时间" min-width="150">
              <template #default="{ row }">{{ barTime(row.time) || '--' }}</template>
            </el-table-column>
            <el-table-column label="信号" width="96" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.signal > 0 ? 'danger' : row.signal < 0 ? 'success' : 'info'" effect="dark">
                  {{ row.reason }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="price" label="价格" min-width="90" align="right" />
          </el-table>
          <el-empty v-else description="暂无信号" :image-size="70" />
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

/* 目录树 | 代码编辑器 | 参数与监控 —— 和 IDE 的三栏布局一致 */
.columns {
  display: grid;
  grid-template-columns:
    var(--strategy-left-width, 280px)
    7px
    minmax(0, 1fr)
    7px
    var(--strategy-right-width, 380px);
  gap: 0;
  align-items: start;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.explorer-card {
  position: sticky;
  top: 0;
}

.rail {
  display: flex;
  flex-direction: column;
  gap: 1px;
  background: var(--qp-border);
}

.columns > :deep(.el-card),
.rail > :deep(.el-card) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.panel :deep(.el-card__header) {
  padding: 12px 16px;
}

.panel :deep(.el-card__body) {
  padding: 16px;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.card-head .section-title {
  margin-bottom: 0;
}

.path {
  font-size: 12px;
  color: var(--qp-muted-2);
  word-break: break-all;
  max-width: 100%;
}

.code-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.analysis-issues {
  margin-top: 10px;
  padding: 9px 11px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.editor-shortcuts {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 8px;
  color: var(--qp-muted);
  font-size: 11px;
}

.editor-shortcuts span {
  display: inline-flex;
  min-height: 24px;
  align-items: center;
  padding: 0 7px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-panel-2);
}

.analysis-issue {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--qp-text-2);
}

.analysis-issue.error {
  color: var(--el-color-danger);
}

.analysis-issue.warning {
  color: var(--el-color-warning);
}

.analysis-location {
  flex: 0 0 auto;
  font-family: var(--qp-font-mono);
  color: var(--qp-muted-2);
}

.muted {
  color: var(--qp-muted-2);
  font-size: 12px;
}

.param-actions {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: 18px;
}

.preview-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: var(--qp-gap-section);
  margin-top: 16px;
  align-items: start;
}

.preview-signals {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.sub-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--qp-text-2);
}

/* 版本历史下拉里的三列信息：版本号 / 说明 / 时间 */
.version-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.version-note {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-time {
  font-size: 11px;
  color: var(--qp-muted-2);
}

.caret {
  margin-left: 2px;
}

@media (max-width: 1320px) {
  .columns {
    grid-template-columns: 260px minmax(0, 1fr);
  }

  /* 右栏放不下时下移成整行，两张卡片并排，避免被挤成窄条 */
  .rail {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: var(--qp-gap-section);
    margin-top: 1px;
  }

  .explorer-card {
    position: static;
  }

  .columns :deep(.panel-resizer) {
    display: none;
  }
}

@media (max-width: 1180px) {
  .columns,
  .rail,
  .preview-body {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
