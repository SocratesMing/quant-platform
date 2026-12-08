<script setup lang="ts">
/**
 * 因子研究页：保存自定义因子定义，预览滚动标准化后的因子序列，
 * 并按多空阈值生成信号，复用平台国内规则 / 快速向量化回测内核。
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import type { EChartsOption } from 'echarts'
import { ElMessage, ElMessageBox } from 'element-plus'
import { backtestApi, factorApi } from '@/api'
import EChart from '@/components/EChart.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import MetricCard from '@/components/MetricCard.vue'
import ResizableDivider from '@/components/ResizableDivider.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { useThemeStore } from '@/stores/theme'
import { chartPalette } from '@/utils/chartTheme'
import { dateOnly, dateTimeShort } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { readPanelWidth } from '@/utils/workspaceStorage'
import type {
  BacktestResult,
  BacktestRunSummary,
  FactorDefinition,
  FactorDefinitionPayload,
  FactorMethod,
  FactorPreview,
  MarketKey,
  Period,
} from '@/types'

const router = useRouter()
const theme = useThemeStore()

const factors = ref<FactorDefinition[]>([])
const selectedId = ref<number | null>(null)
const loading = ref(false)
const saving = ref(false)
const previewing = ref(false)
const backtesting = ref(false)
const preview = ref<FactorPreview | null>(null)
const result = ref<BacktestResult | null>(null)
const recent = ref<BacktestRunSummary[]>([])
const loadedSnapshot = ref('')
const dateRange = ref<[string, string] | null>(null)
const factorLibraryWidth = ref(readPanelWidth('layout.factorLibrary', 264, 220, 360))
const factorLayoutStyle = computed(() => ({
  '--factor-library-width': `${factorLibraryWidth.value}px`,
}))
let releasePageRefresh: (() => void) | null = null

const methodOptions: Array<{ value: FactorMethod; label: string; hint: string }> = [
  { value: 'zscore', label: '滚动 Z-Score', hint: '适合大多数量价因子，阈值通常为 ±1' },
  { value: 'percentile', label: '滚动分位', hint: '把因子转为 0~1 滚动百分位，常用 0.2 / 0.8' },
  { value: 'threshold', label: '原始阈值', hint: '直接比较因子原值，阈值取决于因子量纲' },
]

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '外汇', value: 'forex' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
]

const periods: Array<{ label: string; value: Period }> = [
  { label: '1 分钟', value: '1m' },
  { label: '5 分钟', value: '5m' },
  { label: '15 分钟', value: '15m' },
  { label: '30 分钟', value: '30m' },
  { label: '60 分钟', value: '60m' },
  { label: '日线', value: '1d' },
  { label: '周线', value: '1w' },
  { label: '月线', value: '1M' },
]

const examples = [
  {
    name: '20 日动量',
    expression: 'close / close.shift(20) - 1',
    method: 'zscore' as FactorMethod,
    window: 60,
    long: 1,
    short: -1,
  },
  {
    name: '量价背离',
    expression: 'close.pct_change(5) - volume.pct_change(5)',
    method: 'zscore' as FactorMethod,
    window: 40,
    long: 1,
    short: -1,
  },
  {
    name: '波动压缩',
    expression: '(high - low) / close',
    method: 'percentile' as FactorMethod,
    window: 60,
    long: 0.8,
    short: 0.2,
  },
  {
    name: '均线偏离',
    expression: 'close / close.rolling(20).mean() - 1',
    method: 'zscore' as FactorMethod,
    window: 80,
    long: 1,
    short: -1,
  },
]

const costs = reactive({
  initial_capital: 1_000_000,
  commission_rate: 0.0003,
  min_commission: 5,
  slippage_bps: 1,
  position_pct: 0.95,
  engine: 'domestic' as 'domestic' | 'fast' | 'nautilus',
})

function defaultFactor(): FactorDefinitionPayload {
  return {
    name: '20 日动量',
    description: '收盘价相对 20 个周期前的变化，再做滚动标准化。',
    expression: 'close / close.shift(20) - 1',
    method: 'zscore',
    market: 'a_share',
    symbol: '000001',
    period: '1d',
    adjust: 'qfq',
    window: 60,
    long_threshold: 1,
    short_threshold: -1,
    allow_short: false,
    bars: 500,
    tags: ['动量'],
  }
}

const form = reactive<FactorDefinitionPayload>(defaultFactor())

const selectedFactor = computed(
  () => factors.value.find((item) => item.id === selectedId.value) ?? null,
)
const dirty = computed(() => JSON.stringify(form) !== loadedSnapshot.value)
const activeMethod = computed(
  () => methodOptions.find((item) => item.value === form.method) ?? methodOptions[0],
)

const factorChart = computed<EChartsOption>(() => {
  const palette = chartPalette(theme.isDark)
  const points = preview.value?.points ?? []
  const times = points.map((point) => dateOnly(point.time))
  const values = points.map((point) => point.value)
  const signals = points.map((point) => point.signal)
  return {
    animation: false,
    backgroundColor: 'transparent',
    legend: {
      top: 0,
      textStyle: { color: palette.muted, fontSize: 11 },
      data: ['因子值', '目标仓位'],
    },
    tooltip: {
      trigger: 'axis',
      backgroundColor: palette.tooltipBg,
      borderColor: palette.tooltipBorder,
      textStyle: { color: palette.text, fontSize: 12 },
    },
    grid: [
      { left: 62, right: 18, top: 34, height: '58%' },
      { left: 62, right: 18, top: '76%', height: '14%' },
    ],
    xAxis: [
      {
        type: 'category',
        data: times,
        boundaryGap: false,
        axisLine: { lineStyle: { color: palette.axis } },
        axisLabel: { color: palette.muted, fontSize: 10 },
      },
      {
        type: 'category',
        gridIndex: 1,
        data: times,
        boundaryGap: false,
        axisLine: { lineStyle: { color: palette.axis } },
        axisLabel: { show: false },
      },
    ],
    yAxis: [
      {
        type: 'value',
        scale: true,
        axisLabel: { color: palette.muted, fontSize: 10 },
        splitLine: { lineStyle: { color: palette.grid } },
      },
      {
        type: 'value',
        gridIndex: 1,
        min: -1,
        max: 1,
        interval: 1,
        axisLabel: {
          color: palette.muted,
          fontSize: 10,
          formatter: (value: number) => (value > 0 ? '多' : value < 0 ? '空' : '平'),
        },
        splitLine: { show: false },
      },
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1] },
      { type: 'slider', xAxisIndex: [0, 1], height: 16, bottom: 4 },
    ],
    series: [
      {
        name: '因子值',
        type: 'line',
        data: values,
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1.8, color: palette.accent },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: palette.accentFill },
              { offset: 1, color: 'rgba(0,0,0,0)' },
            ],
          },
        },
        markLine: {
          symbol: 'none',
          label: { color: palette.muted, fontSize: 10 },
          data: [
            { name: '多头阈值', yAxis: form.long_threshold },
            { name: '空头阈值', yAxis: form.short_threshold },
          ],
        },
      },
      {
        name: '目标仓位',
        type: 'line',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: signals,
        showSymbol: false,
        step: 'end',
        lineStyle: { width: 1.4, color: palette.down },
        areaStyle: { color: palette.accentFill },
      },
    ],
  }
})

function snapshot() {
  loadedSnapshot.value = JSON.stringify(form)
}

function applyFactor(row: FactorDefinition) {
  selectedId.value = row.id
  const { id: _id, created_at: _createdAt, updated_at: _updatedAt, ...payload } = row
  Object.assign(form, payload, { tags: [...payload.tags] })
  snapshot()
  preview.value = null
  result.value = null
}

async function confirmDiscard(): Promise<boolean> {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('当前因子有未保存改动，继续会丢弃它们。', '未保存改动', {
      type: 'warning',
      confirmButtonText: '继续',
      cancelButtonText: '取消',
    })
    return true
  } catch {
    return false
  }
}

async function loadFactors(preferredId?: number | null) {
  loading.value = true
  try {
    factors.value = await factorApi.list()
    const targetId = preferredId ?? selectedId.value
    const target =
      factors.value.find((item) => item.id === targetId) ??
      factors.value[0] ??
      null
    if (target) {
      applyFactor(target)
      await loadRecent(target.id)
    } else {
      selectedId.value = null
      Object.assign(form, defaultFactor())
      snapshot()
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '因子列表加载失败')
  } finally {
    loading.value = false
  }
}

async function selectFactor(row: FactorDefinition) {
  if (row.id === selectedId.value && !dirty.value) return
  if (!(await confirmDiscard())) return
  applyFactor(row)
  await loadRecent(row.id)
}

async function createFactor() {
  if (!(await confirmDiscard())) return
  selectedId.value = null
  Object.assign(form, defaultFactor(), { name: `新因子-${new Date().getHours()}${new Date().getMinutes()}` })
  snapshot()
  preview.value = null
  result.value = null
  recent.value = []
}

function normalizePayload(): FactorDefinitionPayload {
  return {
    ...form,
    name: form.name.trim(),
    description: form.description.trim(),
    expression: form.expression.trim(),
    symbol: form.symbol.trim(),
    tags: [...new Set(form.tags.map((item) => item.trim()).filter(Boolean))],
  }
}

async function saveFactor(showMessage = true): Promise<FactorDefinition> {
  saving.value = true
  try {
    const payload = normalizePayload()
    const row = selectedId.value
      ? await factorApi.update(selectedId.value, payload)
      : await factorApi.create(payload)
    const index = factors.value.findIndex((item) => item.id === row.id)
    if (index >= 0) factors.value[index] = row
    else factors.value.unshift(row)
    applyFactor(row)
    if (showMessage) ElMessage.success('因子定义已保存')
    return row
  } finally {
    saving.value = false
  }
}

async function ensureSaved(): Promise<FactorDefinition> {
  if (selectedId.value && !dirty.value) {
    const row = factors.value.find((item) => item.id === selectedId.value)
    if (row) return row
  }
  return saveFactor(false)
}

async function runPreview() {
  previewing.value = true
  try {
    const row = await ensureSaved()
    preview.value = await factorApi.preview(row.id, {
      market: form.market,
      symbol: form.symbol,
      period: form.period,
      adjust: form.adjust,
      bars: form.bars,
      start: dateRange.value?.[0] ?? null,
      end: dateRange.value?.[1] ?? null,
    })
    ElMessage.success(`已计算 ${preview.value.stats.valid_points} 个有效因子值`)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '因子预览失败')
  } finally {
    previewing.value = false
  }
}

async function runBacktest() {
  backtesting.value = true
  try {
    const row = await ensureSaved()
    result.value = await factorApi.backtest(row.id, {
      name: `因子 · ${row.name} · ${form.symbol}`,
      market: form.market,
      symbol: form.symbol,
      period: form.period,
      bars: form.bars,
      start: dateRange.value?.[0] ?? null,
      end: dateRange.value?.[1] ?? null,
      allow_short: form.allow_short,
      ...costs,
    })
    await loadRecent(row.id)
    if (result.value.status === 'failed') {
      ElMessage.error(result.value.error || '因子回测失败')
    } else {
      ElMessage.success('因子回测完成')
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '因子回测失败')
  } finally {
    backtesting.value = false
  }
}

async function loadRecent(factorId: number) {
  try {
    const page = await backtestApi.list({ factor_id: factorId, page: 1, page_size: 8 })
    recent.value = page.items
  } catch {
    recent.value = []
  }
}

async function removeFactor() {
  const row = selectedFactor.value
  if (!row) return
  try {
    await ElMessageBox.confirm(
      `删除因子「${row.name}」？历史回测仍会保留，但不再与该因子关联。`,
      '删除因子',
      { type: 'warning', confirmButtonText: '删除' },
    )
  } catch {
    return
  }
  try {
    await factorApi.remove(row.id)
    ElMessage.success('因子已删除')
    selectedId.value = null
    await loadFactors()
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '删除失败')
  }
}

function useExample(item: (typeof examples)[number]) {
  Object.assign(form, {
    name: item.name,
    expression: item.expression,
    method: item.method,
    window: item.window,
    long_threshold: item.long,
    short_threshold: item.short,
  })
}

function onMethodChange(value: FactorMethod) {
  if (value === 'zscore') {
    form.long_threshold = 1
    form.short_threshold = -1
  } else if (value === 'percentile') {
    form.long_threshold = 0.8
    form.short_threshold = 0.2
  } else {
    form.long_threshold = 0.02
    form.short_threshold = -0.02
  }
}

function openReport(runId: number | null | undefined) {
  if (runId) void router.push({ name: 'backtest-report', params: { id: runId } })
}

function pct(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function number(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return value.toFixed(digits)
}

onMounted(() => {
  releasePageRefresh = registerPageRefresh(async () => {
    if (dirty.value) throw new Error('因子研究有未保存改动，请先保存')
    await loadFactors(selectedId.value)
    if (selectedId.value) await loadRecent(selectedId.value)
  })
  void loadFactors()
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="factor-page page-stack" v-loading="loading">
    <section class="factor-toolbar">
      <div>
        <p class="factor-note">
          用 OHLCV 表达式定义因子，滚动标准化后按阈值生成目标仓位，并复用平台撮合、费用与指标内核完成回测。
        </p>
      </div>
      <div class="head-actions">
        <el-tag effect="plain" type="info">表达式沙箱</el-tag>
        <el-button :loading="previewing" @click="runPreview">
          <el-icon><View /></el-icon>预览因子
        </el-button>
        <el-button type="primary" :loading="backtesting" @click="runBacktest">
          <el-icon><CaretRight /></el-icon>回测因子
        </el-button>
      </div>
    </section>

    <div class="factor-layout" :style="factorLayoutStyle">
      <aside id="factor-library" class="factor-library">
        <div class="library-head">
          <div>
            <strong>我的因子</strong>
            <span>{{ factors.length }} 个</span>
          </div>
          <el-button circle plain size="small" title="新建因子" @click="createFactor">
            <el-icon><Plus /></el-icon>
          </el-button>
        </div>
        <button
          v-for="row in factors"
          :key="row.id"
          type="button"
          class="factor-item"
          :class="{ active: row.id === selectedId }"
          @click="selectFactor(row)"
        >
          <span class="item-top">
            <strong>{{ row.name }}</strong>
            <el-tag size="small" effect="plain">
              {{ methodOptions.find((item) => item.value === row.method)?.label }}
            </el-tag>
          </span>
          <code>{{ row.expression }}</code>
          <span class="item-meta">
            {{ row.market }} · {{ row.symbol }} · {{ row.period }} · {{ dateTimeShort(row.updated_at) }}
          </span>
        </button>
        <button v-if="!factors.length" type="button" class="factor-item empty" @click="createFactor">
          <el-icon><Plus /></el-icon>
          <span>创建第一个因子</span>
        </button>
      </aside>

      <ResizableDivider
        v-model="factorLibraryWidth"
        :min="220"
        :max="360"
        edge="left"
        label="调整因子库宽度"
        storage-key="layout.factorLibrary"
        :default-value="264"
        aria-controls="factor-library"
      />

      <main class="factor-main">
        <el-card shadow="never" class="editor-card">
          <template #header>
            <div class="card-head">
              <div>
                <span class="section-title">{{ selectedId ? '编辑因子' : '新建因子' }}</span>
                <el-tag v-if="dirty" size="small" type="warning" effect="plain">有未保存改动</el-tag>
              </div>
              <div class="card-actions">
                <el-button v-if="selectedId" link type="danger" @click="removeFactor">
                  <el-icon><Delete /></el-icon>删除
                </el-button>
                <el-button :loading="saving" :disabled="!dirty" @click="saveFactor()">
                  <el-icon><Check /></el-icon>保存
                </el-button>
              </div>
            </div>
          </template>

          <el-form label-position="top">
            <div class="form-grid two">
              <el-form-item label="因子名称">
                <el-input v-model="form.name" maxlength="128" show-word-limit placeholder="例如：20 日动量" />
              </el-form-item>
              <el-form-item label="标签">
                <el-select
                  v-model="form.tags"
                  multiple
                  filterable
                  allow-create
                  default-first-option
                  placeholder="动量 / 反转 / 波动 / 量价"
                  style="width: 100%"
                />
              </el-form-item>
            </div>

            <el-form-item label="因子说明">
              <el-input v-model="form.description" type="textarea" :rows="2" maxlength="2000" placeholder="记录经济含义、数据口径和可能的风险" />
            </el-form-item>

            <div class="formula-head">
              <div>
                <span class="field-title">因子表达式</span>
                <span class="field-hint">可用列：open / high / low / close / volume / amount / open_interest，以及 np 和常用 rolling 方法</span>
              </div>
              <el-dropdown trigger="click" @command="(name: string) => useExample(examples.find((item) => item.name === name)!)">
                <el-button size="small">示例因子<el-icon><ArrowDown /></el-icon></el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item v-for="item in examples" :key="item.name" :command="item.name">
                      {{ item.name }}
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
            <el-input
              v-model="form.expression"
              type="textarea"
              :rows="5"
              class="code-input"
              spellcheck="false"
              placeholder="close / close.shift(20) - 1"
            />
            <div class="syntax-hint">
              <span>示例：</span>
              <button type="button" @click="form.expression = 'close / close.shift(20) - 1'">20 日动量</button>
              <button type="button" @click="form.expression = '(close - close.rolling(20).mean()) / close.rolling(20).std()'">价格 Z-Score</button>
              <button type="button" @click="form.expression = 'volume / volume.rolling(20).mean()'">量能扩张</button>
              <button type="button" @click="form.expression = '(high - low) / close'">日内波动</button>
            </div>

            <div class="form-grid three">
              <el-form-item label="市场">
                <el-select v-model="form.market" aria-label="因子市场" style="width: 100%">
                  <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
                </el-select>
              </el-form-item>
              <el-form-item label="标的">
                <SymbolSearch
                  v-model="form.symbol"
                  :market="form.market"
                  width="auto"
                  placeholder="搜索代码 / 名称"
                />
              </el-form-item>
              <el-form-item label="周期 / 复权">
                <div class="inline">
                  <el-select v-model="form.period" aria-label="因子周期" style="width: 120px">
                    <el-option v-for="item in periods" :key="item.value" :label="item.label" :value="item.value" />
                  </el-select>
                  <el-select v-model="form.adjust" aria-label="复权方式" style="flex: 1">
                    <el-option label="前复权" value="qfq" />
                    <el-option label="不复权" value="none" />
                    <el-option label="后复权" value="hfq" />
                  </el-select>
                </div>
              </el-form-item>
              <el-form-item label="K 线根数">
                <el-input-number v-model="form.bars" aria-label="K 线根数" :min="50" :max="5000" :step="50" style="width: 100%" />
              </el-form-item>
              <el-form-item label="时间区间（可选）">
                <el-date-picker
                  v-model="dateRange"
                  type="daterange"
                  value-format="YYYY-MM-DD"
                  start-placeholder="开始日期"
                  end-placeholder="结束日期"
                  aria-label="时间区间"
                  style="width: 100%"
                />
              </el-form-item>
              <el-form-item label="滚动窗口">
                <el-input-number v-model="form.window" aria-label="滚动窗口" :min="5" :max="500" :step="5" style="width: 100%" />
              </el-form-item>
            </div>

            <div class="rule-panel">
              <div class="rule-copy">
                <span class="field-title">信号规则</span>
                <span>{{ activeMethod.hint }}</span>
              </div>
              <div class="form-grid four">
                <el-form-item label="标准化方式">
                  <el-select v-model="form.method" aria-label="标准化方式" style="width: 100%" @change="onMethodChange">
                    <el-option v-for="item in methodOptions" :key="item.value" :label="item.label" :value="item.value" />
                  </el-select>
                </el-form-item>
                <el-form-item label="做多阈值">
                  <el-input-number v-model="form.long_threshold" aria-label="做多阈值" :step="0.1" :precision="4" style="width: 100%" />
                </el-form-item>
                <el-form-item label="做空阈值">
                  <el-input-number v-model="form.short_threshold" aria-label="做空阈值" :step="0.1" :precision="4" style="width: 100%" />
                </el-form-item>
                <el-form-item label="允许做空">
                  <div class="switch-line">
                    <el-switch v-model="form.allow_short" aria-label="允许做空" />
                    <span>跌破空头阈值后开空</span>
                  </div>
                </el-form-item>
              </div>
            </div>
          </el-form>
        </el-card>

        <el-card v-if="preview" shadow="never" class="result-card">
          <template #header>
            <div class="card-head">
              <div>
                <span class="section-title">因子值预览</span>
                <span class="muted">{{ preview.symbol_name || preview.symbol }} · {{ preview.source }}</span>
              </div>
              <span class="muted">{{ preview.start }} → {{ preview.end }}</span>
            </div>
          </template>
          <div class="metric-grid factor-stats">
            <MetricCard label="最新因子值" :value="number(preview.stats.last, 4)" primary />
            <MetricCard label="有效样本" :value="preview.stats.valid_points" :hint="`覆盖率 ${(preview.stats.coverage * 100).toFixed(1)}%`" />
            <MetricCard label="均值 / 标准差" :value="`${number(preview.stats.mean, 3)} / ${number(preview.stats.std, 3)}`" />
            <MetricCard label="多 / 空 / 平" :value="`${preview.stats.long_bars} / ${preview.stats.short_bars} / ${preview.stats.flat_bars}`" />
            <MetricCard label="信号切换" :value="preview.stats.switch_count" unit="次" />
          </div>
          <EChart :option="factorChart" height="430px" />
        </el-card>

        <el-card v-if="result" shadow="never" class="result-card">
          <template #header>
            <div class="card-head">
              <div>
                <span class="section-title">因子回测结果</span>
                <el-tag size="small" effect="plain">{{ result.engine }}</el-tag>
                <span class="muted">{{ result.duration_ms.toFixed(0) }} ms</span>
              </div>
              <el-button v-if="result.run_id" size="small" type="primary" plain @click="openReport(result.run_id)">
                打开完整报告
              </el-button>
            </div>
          </template>
          <el-alert
            v-if="result.status === 'failed'"
            type="error"
            :closable="false"
            show-icon
            :title="result.error || '回测失败'"
          />
          <div class="metric-grid backtest-stats">
            <MetricCard
              label="总收益"
              :value="pct(result.metrics.total_return)"
              :tone="result.metrics.total_return >= 0 ? 'up' : 'down'"
              primary
            />
            <MetricCard label="年化收益" :value="pct(result.metrics.annual_return)" />
            <MetricCard label="夏普比率" :value="number(result.metrics.sharpe_ratio)" />
            <MetricCard label="最大回撤" :value="pct(result.metrics.max_drawdown)" tone="down" />
            <MetricCard label="成交笔数" :value="result.metrics.trade_count" unit="笔" />
            <MetricCard label="胜率" :value="pct(result.metrics.win_rate)" />
          </div>
          <EquityCurveChart :equity="result.equity_curve" height="360px" />
          <el-collapse class="cost-collapse">
            <el-collapse-item title="回测成本与撮合参数" name="costs">
              <div class="form-grid four">
                <el-form-item label="初始资金">
                  <el-input-number v-model="costs.initial_capital" :min="10000" :step="100000" style="width: 100%" />
                </el-form-item>
                <el-form-item label="手续费率">
                  <el-input-number v-model="costs.commission_rate" :min="0" :max="0.05" :step="0.0001" :precision="4" style="width: 100%" />
                </el-form-item>
                <el-form-item label="最小佣金">
                  <el-input-number v-model="costs.min_commission" :min="0" :step="1" style="width: 100%" />
                </el-form-item>
                <el-form-item label="滑点（bp）">
                  <el-input-number v-model="costs.slippage_bps" :min="0" :max="200" :step="0.5" style="width: 100%" />
                </el-form-item>
                <el-form-item label="仓位比例">
                  <el-slider v-model="costs.position_pct" :min="0.05" :max="1" :step="0.05" show-input />
                </el-form-item>
                <el-form-item label="引擎">
                  <el-radio-group v-model="costs.engine" size="small">
                    <el-radio-button value="domestic">国内规则</el-radio-button>
                    <el-radio-button value="fast">快速向量化</el-radio-button>
                    <el-radio-button value="nautilus">Nautilus</el-radio-button>
                  </el-radio-group>
                </el-form-item>
              </div>
              <div class="log-box">
                <div v-for="line in result.logs" :key="line">{{ line }}</div>
              </div>
            </el-collapse-item>
          </el-collapse>
        </el-card>

        <el-card shadow="never" class="history-card">
          <template #header>
            <div class="card-head">
              <span class="section-title">该因子的最近回测</span>
              <el-button link @click="selectedId && loadRecent(selectedId)">刷新</el-button>
            </div>
          </template>
          <el-table :data="recent" size="small" style="width: 100%">
            <el-table-column prop="run_id" label="ID" width="64" />
            <el-table-column label="标的" min-width="136">
              <template #default="{ row }">{{ row.symbol }} · {{ row.engine }}</template>
            </el-table-column>
            <el-table-column label="总收益" width="100" align="right">
              <template #default="{ row }">
                <span :class="row.total_return >= 0 ? 'up' : 'down'">{{ pct(row.total_return) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="夏普" width="84" align="right">
              <template #default="{ row }">{{ number(row.sharpe_ratio) }}</template>
            </el-table-column>
            <el-table-column label="回撤" width="100" align="right">
              <template #default="{ row }">{{ pct(row.max_drawdown) }}</template>
            </el-table-column>
            <el-table-column label="成交" width="76" align="right">
              <template #default="{ row }">{{ row.trade_count }}</template>
            </el-table-column>
            <el-table-column label="时间" width="148">
              <template #default="{ row }">{{ dateTimeShort(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="" width="84" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openReport(row.run_id)">报告</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty description="保存因子后可直接点击「回测因子」" :image-size="52" />
            </template>
          </el-table>
        </el-card>
      </main>
    </div>
  </div>
</template>

<style scoped>
.factor-page {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

.factor-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 40px;
  padding: 6px 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.factor-note {
  max-width: 760px;
  margin: 0;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.5;
}

.head-actions,
.card-actions,
.card-head > div {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.factor-layout {
  display: grid;
  grid-template-columns: var(--factor-library-width, 264px) 7px minmax(0, 1fr);
  gap: 0;
  align-items: start;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.factor-library {
  position: sticky;
  top: 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  max-height: calc(100dvh - 150px);
  overflow: auto;
  padding: 10px;
  border: 0;
  border-radius: 0;
  background: var(--qp-panel);
}

.library-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 3px 3px 9px;
}

.library-head strong {
  color: var(--qp-text);
  font-size: 13px;
}

.library-head span {
  margin-left: 7px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.factor-item {
  display: flex;
  flex-direction: column;
  gap: 7px;
  width: 100%;
  padding: 11px;
  border: 1px solid transparent;
  border-radius: var(--qp-radius-sm);
  color: inherit;
  text-align: left;
  background: transparent;
  cursor: pointer;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    border-color var(--qp-duration-fast) var(--qp-ease-out);
}

.factor-item:hover {
  border-color: var(--qp-border);
  background: var(--qp-panel-2);
}

.factor-item.active {
  border-color: var(--qp-accent-border);
  background: var(--qp-accent-bg);
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.item-top strong {
  overflow: hidden;
  color: var(--qp-text);
  font-size: 12.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.factor-item code {
  overflow: hidden;
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.item-meta {
  overflow: hidden;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.factor-item.empty {
  align-items: center;
  justify-content: center;
  min-height: 120px;
  color: var(--qp-muted);
}

.factor-main {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
  background: var(--qp-border);
}

.factor-main > :deep(.el-card) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.card-head .section-title {
  margin: 0;
}

.muted {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.form-grid {
  display: grid;
  gap: 0 12px;
}

.form-grid.two {
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
}

.form-grid.three {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.form-grid.four {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.formula-head,
.rule-copy {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 2px 0 7px;
}

.rule-copy {
  align-items: flex-start;
  flex-direction: column;
  gap: 3px;
  margin-bottom: 10px;
}

.field-title {
  color: var(--qp-text-2);
  font-size: 12px;
  font-weight: 600;
}

.field-hint,
.rule-copy > span:last-child {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  line-height: 1.5;
}

.code-input :deep(textarea) {
  min-height: 120px;
  padding: 13px 14px;
  color: var(--qp-accent-strong);
  font-family: var(--qp-font-mono);
  font-size: 13px;
  line-height: 1.7;
  tab-size: 2;
}

.syntax-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin: 7px 0 15px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.syntax-hint button {
  padding: 2px 7px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  color: var(--qp-muted);
  background: var(--qp-panel-2);
  cursor: pointer;
}

.syntax-hint button:hover {
  border-color: var(--qp-accent-border);
  color: var(--qp-accent-text);
}

.rule-panel {
  margin-top: 4px;
  padding: 13px 14px 0;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
}

.inline,
.switch-line {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.inline :deep(.symbol-search) {
  flex: 1;
  min-width: 0;
}

.switch-line span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.factor-stats,
.backtest-stats {
  margin-bottom: 8px;
}

.factor-stats {
  grid-template-columns: repeat(5, minmax(120px, 1fr));
}

.backtest-stats {
  grid-template-columns: repeat(6, minmax(110px, 1fr));
  margin: 12px 0;
}

.result-card {
  overflow: hidden;
}

.cost-collapse {
  margin-top: 8px;
}

.log-box {
  max-height: 180px;
  overflow: auto;
  padding: 10px 12px;
  border-radius: var(--qp-radius);
  color: var(--qp-muted);
  background: var(--qp-panel-3);
  font-family: var(--qp-font-mono);
  font-size: 11px;
  line-height: 1.7;
}

@media (max-width: 1180px) {
  .factor-layout {
    grid-template-columns: 220px minmax(0, 1fr);
  }

  .factor-layout :deep(.panel-resizer) {
    display: none;
  }

  .form-grid.four,
  .backtest-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 880px) {
  .factor-toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .factor-layout {
    grid-template-columns: 1fr;
  }

  .factor-library {
    position: static;
    max-height: 250px;
  }

  .form-grid.two,
  .form-grid.three,
  .form-grid.four,
  .factor-stats,
  .backtest-stats {
    grid-template-columns: 1fr;
  }
}
</style>
