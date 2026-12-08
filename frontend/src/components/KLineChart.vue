<script setup lang="ts">
/**
 * K 线图：基于 klinecharts v9。
 *
 * 支持主图指标（MA / EMA / BOLL / SAR）、附图指标（VOL / MACD / KDJ / RSI / CCI / WR）、
 * 十字光标、滚轮缩放、拖拽平移，以及线段 / 射线 / 水平线 / 垂直线 / 价格线 /
 * 斐波那契 / 矩形等画线工具，交互接近 TradingView。
 *
 * 传 `markers` 还能在 K 线上标出买卖点（回测报告用）。
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  CandleType,
  dispose,
  init,
  registerOverlay,
  type Chart,
  type Overlay,
  type OverlayFigure,
} from 'klinecharts'
import { useThemeStore } from '@/stores/theme'
import { chartPalette } from '@/utils/chartTheme'
import {
  readChartPreferences,
  writeChartPreferences,
  type ChartType,
  type StoredChartPoint,
  type StoredDrawing,
} from '@/utils/workspaceStorage'
import type { KlineBar, KlineMarker, Period } from '@/types'

const props = withDefaults(
  defineProps<{
    bars: KlineBar[]
    name?: string
    height?: string
    loading?: boolean
    /** 买卖点标注（回测报告用），时间需落在 `bars` 覆盖范围内 */
    markers?: KlineMarker[]
    period?: Period
    adjust?: string
    showPeriodControl?: boolean
    showAdjustControl?: boolean
    /** 用于保存图表类型与用户画线的稳定上下文，例如 a_share.000001 */
    persistKey?: string
    /** 国债收益率等没有成交量的数据源可关闭 VOL 附图。 */
    volumeEnabled?: boolean
  }>(),
  {
    name: '',
    height: '460px',
    loading: false,
    markers: () => [],
    period: '1d',
    adjust: 'qfq',
    showPeriodControl: false,
    showAdjustControl: false,
    persistKey: '',
    volumeEnabled: true,
  },
)

const emit = defineEmits<{
  'update:period': [Period]
  'update:adjust': [string]
}>()

const theme = useThemeStore()
const root = ref<HTMLDivElement | null>(null)
const host = ref<HTMLDivElement | null>(null)
const chart = shallowRef<Chart | null>(null)
const chartType = ref<ChartType>('candle_solid')
const isFullscreen = ref(false)

const MAIN_INDICATORS = ['MA', 'EMA', 'BOLL', 'SAR'] as const
const SUB_INDICATORS = ['VOL', 'MACD', 'KDJ', 'RSI', 'CCI', 'WR'] as const
const PERIOD_OPTIONS: Array<{ label: string; value: Period }> = [
  { label: '1分', value: '1m' },
  { label: '5分', value: '5m' },
  { label: '15分', value: '15m' },
  { label: '30分', value: '30m' },
  { label: '60分', value: '60m' },
  { label: '日线', value: '1d' },
  { label: '周线', value: '1w' },
]
const CHART_TYPES: Array<{ label: string; value: ChartType }> = [
  { label: 'K线', value: 'candle_solid' },
  { label: 'OHLC', value: 'ohlc' },
  { label: '面积', value: 'area' },
]
const DRAW_TOOLS = [
  { name: 'segment', label: '线段' },
  { name: 'rayLine', label: '射线' },
  { name: 'horizontalStraightLine', label: '水平线' },
  { name: 'verticalStraightLine', label: '垂直线' },
  { name: 'priceLine', label: '价格线' },
  { name: 'fibonacciLine', label: '斐波那契' },
  { name: 'rect', label: '矩形' },
] as const

const mainIndicator = ref<(typeof MAIN_INDICATORS)[number]>('MA')
const subIndicators = ref<string[]>(props.volumeEnabled ? ['VOL', 'MACD'] : ['MACD'])
const availableSubIndicators = computed(() =>
  SUB_INDICATORS.filter((item) => props.volumeEnabled || item !== 'VOL'),
)
const activeTool = ref('')
const showMarkers = ref(true)
const drawingIds = new Set<string>()
let resizeObserver: ResizeObserver | null = null
let storageWarningShown = false

const chartStorageKey = computed(() =>
  props.persistKey
    ? `${props.persistKey}.${props.period ?? 'default'}.${props.adjust ?? 'default'}`
    : '',
)

/** 自定义叠加层：把回测成交映射成「买（红，向下标注）/ 卖（绿，向上标注）」的箭头 + 文字。 */
const MARKER_OVERLAY = 'qpTradeMarker'
let markerTemplateReady = false

function ensureMarkerTemplate() {
  if (markerTemplateReady) return
  registerOverlay({
    name: MARKER_OVERLAY,
    totalStep: 2,
    lock: true,
    createPointFigures: ({ coordinates, overlay }) => {
      const point = coordinates[0]
      if (!point) return []
      const data = (overlay.extendData ?? {}) as {
        down?: boolean
        color?: string
        text?: string
        subtext?: string
        stack?: number
      }
      const dir = data.down ? 1 : -1
      const color = data.color ?? chartPalette(theme.isDark).accent
      const bg = theme.isDark ? 'rgba(23, 27, 38, 0.88)' : 'rgba(255, 255, 255, 0.92)'
      const stem = 36 + (data.stack ?? 0) * 32
      const startY = point.y + dir * 7
      const lineEndY = startY + dir * stem
      const arrowEndY = lineEndY + dir * 6
      const subtext = (data.subtext ?? '').trim()
      const mainY = subtext
        ? (dir > 0 ? arrowEndY + 4 : arrowEndY - 18)
        : arrowEndY + dir * 4
      const subY = dir > 0 ? arrowEndY + 18 : arrowEndY - 4

      const figures: OverlayFigure[] = [
        {
          type: 'circle',
          attrs: { x: point.x, y: point.y, r: 3.5 },
          styles: { style: 'fill', color, borderColor: bg, borderSize: 1 },
          ignoreEvent: true,
        },
        {
          type: 'line',
          attrs: { coordinates: [{ x: point.x, y: startY }, { x: point.x, y: lineEndY }] },
          styles: { color, size: 1.2, style: 'solid' },
          ignoreEvent: true,
        },
        {
          type: 'polygon',
          attrs: {
            coordinates: [
              { x: point.x, y: lineEndY },
              { x: point.x - 4, y: arrowEndY },
              { x: point.x + 4, y: arrowEndY },
            ],
          },
          styles: { style: 'fill', color, borderColor: color, borderSize: 0 },
          ignoreEvent: true,
        },
        {
          type: 'text',
          attrs: {
            x: point.x,
            y: mainY,
            text: data.text ?? '',
            align: 'center',
            baseline: dir > 0 ? 'top' : 'bottom',
          },
          styles: {
            color,
            size: 10.5,
            weight: '600',
            family: 'Consolas, monospace',
            backgroundColor: bg,
            borderColor: color,
            borderSize: 0.6,
            borderRadius: 3,
            paddingLeft: 4,
            paddingRight: 4,
            paddingTop: 1,
            paddingBottom: 1,
          },
          ignoreEvent: true,
        },
      ]
      if (subtext) {
        figures.push({
          type: 'text',
          attrs: {
            x: point.x,
            y: subY,
            text: subtext,
            align: 'center',
            baseline: dir > 0 ? 'top' : 'bottom',
          },
          styles: {
            color: chartPalette(theme.isDark).text,
            size: 10,
            weight: '500',
            family: 'Consolas, monospace',
            backgroundColor: bg,
            borderColor: 'rgba(0,0,0,0)',
            borderSize: 0,
            borderRadius: 2,
            paddingLeft: 3,
            paddingRight: 3,
            paddingTop: 1,
            paddingBottom: 1,
          },
          ignoreEvent: true,
        })
      }
      return figures
    },
  })
  markerTemplateReady = true
}

/** klinecharts 的指标/叠加层 API 在异常参数下可能抛错，统一保护，避免整页崩。 */
function safely(action: () => void) {
  try {
    action()
  } catch (error) {
    console.warn('[klinecharts]', error)
  }
}

let subPanes: string[] = []

function buildStyles() {
  const palette = chartPalette(theme.isDark)
  const axis = palette.axis
  const text = palette.muted
  const textStrong = palette.text
  return {
    grid: {
      horizontal: { color: palette.grid },
      vertical: { color: palette.grid },
    },
    candle: {
      type: chartType.value as CandleType,
      bar: {
        upColor: palette.up,
        downColor: palette.down,
        upBorderColor: palette.up,
        downBorderColor: palette.down,
        upWickColor: palette.up,
        downWickColor: palette.down,
        noChangeColor: text,
      },
      area: {
        lineColor: palette.accent,
        backgroundColor: palette.accentFill,
      },
      priceMark: {
        high: { color: textStrong },
        low: { color: textStrong },
        last: {
          upColor: palette.up,
          downColor: palette.down,
          noChangeColor: text,
          text: { color: '#ffffff' },
        },
      },
      tooltip: {
        text: { color: textStrong, size: 12, family: "'JetBrains Mono', 'Inter', monospace" },
      },
    },
    indicator: {
      lines: [
        { color: palette.ma[0] },
        { color: palette.ma[1] },
        { color: palette.ma[2] },
        { color: palette.ma[3] },
        { color: palette.up },
      ],
      bars: [{ upColor: palette.up, downColor: palette.down, noChangeColor: text }],
      tooltip: { text: { color: textStrong, size: 12, family: "'JetBrains Mono', 'Inter', monospace" } },
    },
    xAxis: {
      axisLine: { color: axis },
      tickLine: { color: axis },
      tickText: { color: text, family: "'JetBrains Mono', monospace", size: 11 },
    },
    yAxis: {
      axisLine: { color: axis },
      tickLine: { color: axis },
      tickText: { color: text, family: "'JetBrains Mono', monospace", size: 11 },
    },
    separator: { color: axis },
    crosshair: {
      horizontal: {
        line: { color: text },
        text: { backgroundColor: palette.accent, borderColor: palette.accent },
      },
      vertical: {
        line: { color: text },
        text: { backgroundColor: palette.accent, borderColor: palette.accent },
      },
    },
    overlay: {
      line: { color: palette.accent },
      text: { color: textStrong },
      rect: { color: palette.accentFill, borderColor: palette.accent },
      circle: { color: palette.accentFill, borderColor: palette.accent },
    },
  }
}

function toKlineData(bars: KlineBar[]) {
  const seen = new Set<number>()
  return bars
    .map((bar) => ({
      timestamp: new Date(String(bar.time).replace(' ', 'T')).getTime(),
      open: Number(bar.open),
      high: Number(bar.high),
      low: Number(bar.low),
      close: Number(bar.close),
      volume: Number(bar.volume ?? 0),
      turnover: Number(bar.amount ?? 0),
    }))
    .filter((item) => Number.isFinite(item.timestamp) && item.close > 0)
    .sort((left, right) => left.timestamp - right.timestamp)
    .filter((item) => {
      if (seen.has(item.timestamp)) return false
      seen.add(item.timestamp)
      return true
    })
}

function applyStyles() {
  const instance = chart.value
  if (!instance) return
  safely(() => instance.setStyles(buildStyles() as Parameters<Chart['setStyles']>[0]))
}

function overlaySnapshot(overlay: Overlay): StoredDrawing {
  return {
    name: overlay.name,
    points: overlay.points.map((point) => ({
      dataIndex: point.dataIndex,
      timestamp: point.timestamp,
      value: point.value,
    })),
  }
}

function captureDrawings(): StoredDrawing[] {
  const instance = chart.value
  if (!instance) return []
  return [...drawingIds]
    .map((id) => instance.getOverlayById(id))
    .filter((overlay): overlay is Overlay => Boolean(overlay))
    .map(overlaySnapshot)
}

function persistChartState(): void {
  if (!chartStorageKey.value) return
  const saved = writeChartPreferences(chartStorageKey.value, {
    chartType: chartType.value,
    drawings: captureDrawings(),
  })
  if (!saved && !storageWarningShown) {
    storageWarningShown = true
    ElMessage.warning('浏览器本地存储不可用，图表周期和画线仅保留在本次会话')
  }
}

function trackOverlay(id: string | null, persist = true): void {
  const instance = chart.value
  if (!instance || !id) return
  drawingIds.add(id)
  const onFinished = (): boolean => {
    requestAnimationFrame(() => {
      if (instance.getOverlayById(id) && persist) persistChartState()
    })
    return false
  }
  safely(() =>
    instance.overrideOverlay({
      id,
      onDrawEnd: onFinished,
      onPressedMoveEnd: onFinished,
      onRemoved: () => {
        drawingIds.delete(id)
        if (persist) persistChartState()
        return false
      },
    }),
  )
}

function clearTrackedDrawings(persist = false): void {
  const instance = chart.value
  if (!instance) {
    drawingIds.clear()
    return
  }
  for (const id of [...drawingIds]) {
    drawingIds.delete(id)
    safely(() => instance.removeOverlay(id))
  }
  if (persist) persistChartState()
}

function restoreDrawings(): void {
  const instance = chart.value
  if (!instance || !chartStorageKey.value) return
  clearTrackedDrawings(false)
  const preferences = readChartPreferences(chartStorageKey.value)
  chartType.value = preferences.chartType
  for (const drawing of preferences.drawings) {
    const points: StoredChartPoint[] = Array.isArray(drawing.points) ? drawing.points : []
    if (!drawing.name || !points.length) continue
    try {
      const id = instance.createOverlay({
        name: drawing.name,
        points,
        lock: true,
        zLevel: 10,
      })
      trackOverlay(typeof id === 'string' ? id : null, false)
    } catch {
      // Ignore unsupported or stale overlay definitions from older chart versions.
    }
  }
  applyStyles()
}

function applyPrecision() {
  const instance = chart.value
  const last = props.bars[props.bars.length - 1]
  if (!instance || !last) return
  const price = Number(last.close)
  const precision = price >= 1000 ? 2 : price >= 10 ? 2 : price >= 1 ? 4 : 5
  safely(() => instance.setPriceVolumePrecision(precision, 0))
}

function rebuildIndicators() {
  const instance = chart.value
  if (!instance) return
  for (const name of MAIN_INDICATORS) {
    safely(() => instance.removeIndicator('candle_pane', name))
  }
  for (const paneId of subPanes) {
    safely(() => instance.removeIndicator(paneId))
  }
  subPanes = []
  safely(() => instance.createIndicator(mainIndicator.value, false, { id: 'candle_pane' }))
  for (const name of subIndicators.value) {
    const paneId = (() => {
      try {
        return instance.createIndicator(name)
      } catch (error) {
        console.warn('[klinecharts] createIndicator', name, error)
        return null
      }
    })()
    if (paneId) subPanes.push(paneId)
  }
}

function applyData() {
  const instance = chart.value
  if (!instance) return
  safely(() => instance.applyNewData(toKlineData(props.bars)))
  applyPrecision()
  rebuildMarkers()
}

function timeToTimestamp(time: string) {
  return new Date(String(time).replace(' ', 'T')).getTime()
}

/** 重建买卖点标注：先按叠加层名字清掉旧的，避免数据刷新后重复堆叠。 */
function rebuildMarkers() {
  const instance = chart.value
  if (!instance) return
  ensureMarkerTemplate()
  safely(() => instance.removeOverlay({ name: MARKER_OVERLAY }))
  if (!showMarkers.value || !props.markers.length) return
  const known = new Set(toKlineData(props.bars).map((item) => item.timestamp))
  const stacked = new Map<string, number>()
  for (const marker of props.markers) {
    const timestamp = timeToTimestamp(marker.time)
    const price = Number(marker.price)
    // 时间对不上（区间外 / 周期不一致）就跳过，避免叠加层落不到 K 线上
    if (!known.has(timestamp) || !Number.isFinite(price)) continue
    const buy = marker.side === 'buy'
    const stackKey = `${timestamp}:${marker.side}`
    const stack = stacked.get(stackKey) ?? 0
    stacked.set(stackKey, stack + 1)
    safely(() =>
      instance.createOverlay({
        name: MARKER_OVERLAY,
        lock: true,
        zLevel: 20,
        points: [{ timestamp, value: price }],
        extendData: {
          down: buy,
          color: buy ? chartPalette(theme.isDark).up : chartPalette(theme.isDark).down,
          text: marker.text,
          subtext: marker.subtext ?? '',
          stack,
        },
      }),
    )
  }
}

function mount() {
  if (!host.value) return
  chart.value = init(host.value, { locale: 'zh-CN', timezone: 'Asia/Shanghai' })
  applyStyles()
  rebuildIndicators()
  applyData()
  restoreDrawings()
}

function startDraw(name: string) {
  const instance = chart.value
  if (!instance) return
  activeTool.value = name
  safely(() => {
    const id = instance.createOverlay({ name, lock: false })
    trackOverlay(typeof id === 'string' ? id : null)
  })
}

function clearDrawings() {
  const instance = chart.value
  if (!instance) return
  activeTool.value = ''
  clearTrackedDrawings(false)
  if (chartStorageKey.value) {
    writeChartPreferences(chartStorageKey.value, { chartType: chartType.value, drawings: [] })
  }
}

function resetView() {
  activeTool.value = ''
  applyData()
  chart.value?.scrollToRealTime(180)
}

function focusTime(time: string) {
  const instance = chart.value
  const ts = timeToTimestamp(time)
  if (!instance || !Number.isFinite(ts)) return
  safely(() => instance.scrollToTimestamp(ts, 160))
}

function refreshLayout(showLatest = false) {
  const instance = chart.value
  const element = host.value
  if (!instance || !element) return
  const rect = element.getBoundingClientRect()
  // 标签页隐藏时容器为 0×0，此时 resize 会把内部布局压坏，直接跳过。
  if (rect.width < 2 || rect.height < 2) return
  safely(() => instance.resize())
  applyData()
  if (showLatest) safely(() => instance.scrollToRealTime(180))
}

defineExpose({ focusTime, resetView, refreshLayout })

async function toggleFullscreen(): Promise<void> {
  const element = root.value
  if (!element) return
  if (document.fullscreenElement === element) {
    await document.exitFullscreen()
    return
  }
  await element.requestFullscreen()
}

function onFullscreenChange(): void {
  isFullscreen.value = document.fullscreenElement === root.value
  window.setTimeout(() => chart.value?.resize(), 80)
}

function onRootKeydown(event: KeyboardEvent): void {
  if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) return
  if (event.key.toLowerCase() !== 'f' || event.metaKey || event.ctrlKey || event.altKey) return
  event.preventDefault()
  void toggleFullscreen()
}

onMounted(() => {
  mount()
  document.addEventListener('fullscreenchange', onFullscreenChange)
  if (host.value) {
    resizeObserver = new ResizeObserver(() => {
      const element = host.value
      if (!element) return
      const rect = element.getBoundingClientRect()
      // 切到其它标签页时容器会被隐藏为 0×0；忽略这次 resize，避免图表内部
      // 布局被压成 0 后切回来出现错位/残影。
      if (rect.width < 2 || rect.height < 2) return
      chart.value?.resize()
    })
    resizeObserver.observe(host.value)
  }
})

watch(
  () => props.bars,
  () => applyData(),
)

watch(
  () => props.markers,
  () => rebuildMarkers(),
  { deep: true },
)

watch(showMarkers, () => rebuildMarkers())

watch(
  () => theme.isDark,
  () => applyStyles(),
)

watch([mainIndicator, subIndicators], () => rebuildIndicators(), { deep: true })
watch(
  () => props.volumeEnabled,
  (enabled) => {
    if (!enabled) subIndicators.value = subIndicators.value.filter((item) => item !== 'VOL')
  },
)

watch(chartType, () => {
  applyStyles()
  persistChartState()
})

watch(chartStorageKey, () => restoreDrawings())

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  const instance = chart.value
  chart.value = null
  subPanes = []
  drawingIds.clear()
  if (instance) safely(() => dispose(instance))
})
</script>

<template>
  <div
    ref="root"
    class="kline"
    :class="{ 'is-fullscreen': isFullscreen }"
    tabindex="0"
    aria-label="K 线图表工作区"
    aria-keyshortcuts="F"
    @keydown="onRootKeydown"
  >
    <div class="kline-toolbar">
      <div v-if="showPeriodControl" class="chart-periods" aria-label="K 线周期">
        <button
          v-for="item in PERIOD_OPTIONS"
          :key="item.value"
          type="button"
          :class="{ active: item.value === period }"
          @click="emit('update:period', item.value)"
        >
          {{ item.label }}
        </button>
      </div>

      <el-select
        v-if="showAdjustControl"
        :model-value="adjust"
        size="small"
        style="width: 96px"
        aria-label="复权方式"
        @update:model-value="emit('update:adjust', String($event))"
      >
        <el-option label="前复权" value="qfq" />
        <el-option label="后复权" value="hfq" />
        <el-option label="不复权" value="none" />
      </el-select>

      <div class="toolbar-group chart-kinds" aria-label="图表类型">
        <button
          v-for="item in CHART_TYPES"
          :key="item.value"
          type="button"
          :class="{ active: chartType === item.value }"
          @click="chartType = item.value"
        >
          {{ item.label }}
        </button>
      </div>

      <el-select v-model="mainIndicator" size="small" style="width: 92px" aria-label="主图指标">
        <el-option v-for="item in MAIN_INDICATORS" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select
        v-model="subIndicators"
        multiple
        collapse-tags
        collapse-tags-tooltip
        size="small"
        placeholder="附图指标"
        style="width: 166px"
        aria-label="附图指标"
      >
        <el-option v-for="item in availableSubIndicators" :key="item" :label="item" :value="item" />
      </el-select>

      <el-dropdown trigger="click" @command="(name: string) => startDraw(name)">
        <el-button size="small">
          <el-icon><EditPen /></el-icon>画线工具
          <el-icon><ArrowDown /></el-icon>
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="tool in DRAW_TOOLS" :key="tool.name" :command="tool.name">
              {{ tool.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>

      <span v-if="activeTool" class="active-tool">
        正在使用：{{ DRAW_TOOLS.find((tool) => tool.name === activeTool)?.label }}
      </span>
      <el-button size="small" text @click="clearDrawings">清除画线</el-button>
      <el-button size="small" text @click="resetView">最近行情</el-button>

      <template v-if="props.markers.length">
        <el-checkbox v-model="showMarkers" size="small">买卖点</el-checkbox>
        <span class="marker-legend">
          <span class="dot buy" />买
          <span class="dot sell" />卖
        </span>
      </template>

      <div class="toolbar-spacer" />
      <span class="tip">滚轮缩放 · 拖拽平移 · 聚焦后按 F 全屏</span>
      <el-button
        size="small"
        :aria-label="isFullscreen ? '退出全屏' : '全屏查看图表'"
        :title="isFullscreen ? '退出全屏（Esc）' : '全屏查看（F）'"
        @click="toggleFullscreen"
      >
        <el-icon><component :is="isFullscreen ? 'CloseBold' : 'FullScreen'" /></el-icon>
      </el-button>
    </div>
    <div ref="host" v-loading="loading" class="kline-host" :style="{ height }" />
  </div>
</template>

<style scoped>
.kline {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
  outline: none;
}

.kline-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-height: 32px;
}

.chart-periods,
.chart-kinds {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-3);
}

.chart-periods button,
.chart-kinds button {
  min-width: 34px;
  height: 26px;
  padding: 0 7px;
  border: 0;
  border-radius: 3px;
  background: transparent;
  color: var(--qp-muted);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.chart-periods button:hover,
.chart-kinds button:hover {
  color: var(--qp-text);
}

.chart-periods button.active,
.chart-kinds button.active {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
}

.active-tool {
  color: var(--qp-accent-text);
  font-size: 11px;
}

.toolbar-spacer {
  flex: 1;
  min-width: 8px;
}

.tip {
  font-size: 11px;
  color: var(--qp-muted);
}

.marker-legend {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--qp-muted-2);
}

.marker-legend .dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.marker-legend .dot.buy {
  background: var(--qp-up);
}

.marker-legend .dot.sell {
  background: var(--qp-down);
}

.kline-host {
  --kline-bg: transparent;
  width: 100%;
  min-height: 260px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  overflow: hidden;
  background: var(--kline-bg);
}

:global(html.dark) .kline-host {
  --kline-bg: #171b26;
}

.kline-host :deep(canvas),
.kline-host :deep(.k-line-chart) {
  background: var(--kline-bg) !important;
}

.kline.is-fullscreen {
  width: 100vw;
  height: 100dvh;
  padding: 10px;
  background: var(--qp-canvas);
}

.kline.is-fullscreen .kline-toolbar {
  flex: 0 0 auto;
  padding: 0 4px;
}

.kline.is-fullscreen .kline-host {
  height: calc(100dvh - 58px) !important;
  min-height: 0;
  flex: 1;
}

.kline:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: 3px;
}

@media (max-width: 760px) {
  .kline-toolbar {
    align-items: flex-start;
  }

  .chart-periods {
    width: 100%;
    overflow-x: auto;
  }

  .tip {
    display: none;
  }

  .toolbar-spacer {
    display: none;
  }
}
</style>
