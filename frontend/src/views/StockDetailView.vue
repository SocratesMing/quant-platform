<script setup lang="ts">
/**
 * 个股 / 品种详情页：行情中心的 K 线卡片、涨停股池行、板块成分股点击后进入。
 *
 * 复用行情中心的取数接口（K 线 / 快照 / 五档），默认按 A 股口径打开，
 * 其他市场可以通过 ?market=futures 之类的查询参数进入。
 *
 * A 股标的额外展示「公司简况 / 财务信息 / 资金流入流出」三块基本面数据
 * （`/ashare/stock/{symbol}`）；其它市场没有对应口径，只提示而不请求。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ashareApi, marketApi } from '@/api'
import { useAsyncResource } from '@/composables/useAsyncResource'
import { useWatchlistStore } from '@/stores/watchlist'
import { useRealtimeStore } from '@/stores/realtime'
import DetailHeader from '@/components/DetailHeader.vue'
import KLineChart from '@/components/KLineChart.vue'
import OrderBookPanel from '@/components/OrderBookPanel.vue'
import QuoteHeader from '@/components/QuoteHeader.vue'
import ResizableDivider from '@/components/ResizableDivider.vue'
import StockFinancialPanel from '@/components/StockFinancialPanel.vue'
import StockFundFlowPanel from '@/components/StockFundFlowPanel.vue'
import StockProfilePanel from '@/components/StockProfilePanel.vue'
import { blockIssues, compact, dateTime, fmt, pct, tone } from '@/utils/format'
import { matchesDataset, onDatasetChange } from '@/utils/dataEvents'
import { readPanelWidth, readWorkspace, writeWorkspace } from '@/utils/workspaceStorage'
import type {
  AshareStockDetail,
  KlineResponse,
  MarketKey,
  OrderBookResponse,
  Period,
  QuoteSnapshot,
} from '@/types'

const SNAPSHOT_MAX_AGE_MS = 12 * 60 * 60 * 1000

const route = useRoute()
const router = useRouter()
const watchlist = useWatchlistStore()
const realtime = useRealtimeStore()

const MARKET_LABELS: Record<string, string> = {
  a_share: 'A 股',
  futures: '期货',
  metals: '贵金属',
  forex: '外汇',
  us_stock: '美股',
  hk_stock: '港股',
}

const symbol = computed(() => String(route.params.symbol ?? ''))
const market = computed(() => String(route.query.market ?? 'a_share') as MarketKey)
const queryName = computed(() => String(route.query.name ?? ''))

/** 基本面（公司 / 财务 / 资金）只有 A 股个股口径，其它市场不请求。 */
const isAshareStock = computed(() => market.value === 'a_share' && /^\d{6}$/.test(symbol.value))

interface ChartPreference {
  period: Period
  adjust: string
}

const chartPreferenceKey = computed(() => `chart.preference.${market.value}.${symbol.value}`)
const initialChartPreference = readWorkspace<ChartPreference | null>(
  chartPreferenceKey.value,
  null,
  (value): value is ChartPreference | null => (
    value === null
    || (
      typeof value === 'object'
      && ['1m', '5m', '15m', '30m', '60m', '1d', '1w'].includes(String((value as ChartPreference).period))
      && ['qfq', 'hfq', 'none'].includes(String((value as ChartPreference).adjust))
    )
  ),
)
const period = ref<Period>(initialChartPreference?.period ?? '1d')
const adjust = ref(initialChartPreference?.adjust ?? 'qfq')
const detailRailWidth = ref(readPanelWidth('layout.detailRail', 360, 280, 480))
const klineRes = useAsyncResource<KlineResponse>({
  resetOnMiss: true,
  fallbackError: 'K 线加载失败',
})
const quoteRes = useAsyncResource<QuoteSnapshot>({
  persistMaxAgeMs: SNAPSHOT_MAX_AGE_MS,
  resetOnMiss: true,
  fallbackError: '实时快照加载失败',
})
const orderbookRes = useAsyncResource<OrderBookResponse>({
  persistMaxAgeMs: SNAPSHOT_MAX_AGE_MS,
  resetOnMiss: true,
  fallbackError: '盘口加载失败',
})
const stockRes = useAsyncResource<AshareStockDetail>({
  resetOnMiss: true,
  fallbackError: '基本面加载失败',
})

const kline = klineRes.data
const quote = quoteRes.data
const orderbook = orderbookRes.data
const stock = stockRes.data
const detailTab = ref<'fund-flow' | 'financial' | 'profile'>('fund-flow')

const bars = computed(() => kline.value?.bars ?? [])
const technicalRange = computed(() => {
  const source = bars.value.slice(-250)
  const first = source[0]
  const latest = source.at(-1)
  if (!first || !latest) return null

  const high = Math.max(...source.map((bar) => bar.high))
  const low = Math.min(...source.map((bar) => bar.low))
  const span = high - low
  const recentVolumes = source.slice(-20).map((bar) => bar.volume)
  const averageVolume = recentVolumes.reduce((sum, value) => sum + value, 0) / recentVolumes.length

  return {
    count: source.length,
    start: first.time,
    end: latest.time,
    high,
    low,
    latest: latest.close,
    changePct: first.close ? ((latest.close - first.close) / first.close) * 100 : 0,
    position: span > 0 ? Math.min(100, Math.max(0, ((latest.close - low) / span) * 100)) : 50,
    volumeRatio: averageVolume > 0 ? latest.volume / averageVolume : 0,
  }
})
const liveQuote = computed(() => realtime.quoteFor(market.value, symbol.value) ?? quote.value)
const liveOrderbook = computed(
  () => realtime.bookFor(market.value, symbol.value) ?? orderbook.value,
)
const klineLoading = klineRes.loading
const quoteLoading = computed(() => quoteRes.loading.value && !liveQuote.value)
const orderbookLoading = computed(() => orderbookRes.loading.value && !liveOrderbook.value)
const stockLoading = stockRes.loading
const loading = computed(() => klineLoading.value || quoteLoading.value || orderbookLoading.value)
const error = computed(() => {
  const failures = [
    klineRes.error.value ? 'K 线' : '',
    quoteRes.error.value ? '实时快照' : '',
    orderbookRes.error.value ? '盘口' : '',
  ].filter(Boolean)
  return failures.length ? `${failures.join('、')}本次未获取到，其余区块仍可查看` : ''
})
const title = computed(
  () => stock.value?.name || liveQuote.value?.name || kline.value?.name || queryName.value || symbol.value,
)
const detailGridStyle = computed(() => ({
  '--detail-rail-width': `${detailRailWidth.value}px`,
}))
const issues = computed(() => blockIssues(stock.value?.errors))
let unsubscribeDataEvents: (() => void) | null = null
let unsubscribeRealtime: (() => void) | null = null
let unsubscribeRealtimeBook: (() => void) | null = null
let suppressChartWatch = false
let chartStorageWarningShown = false

function klineCacheKey() {
  return `detail.kline.${market.value}:${symbol.value}:${period.value}:${adjust.value}`
}

function symbolCacheKey() {
  return `${market.value}:${symbol.value}`
}

function hydrateFromCache() {
  const symKey = symbolCacheKey()
  klineRes.hydrate(klineCacheKey())
  quoteRes.hydrate(`detail.quote.${symKey}`)
  orderbookRes.hydrate(`detail.book.${symKey}`)
  if (isAshareStock.value) {
    stockRes.hydrate(`detail.stock.${symbol.value}`)
  } else {
    stockRes.invalidate()
    stock.value = null
    stockRes.loading.value = false
    stockRes.error.value = ''
  }
}

/** 三个行情区块彻底解耦：K 线、实时快照、五档盘口谁先回来谁先渲染，互不拖慢。 */
async function loadKline() {
  if (!symbol.value) return
  await klineRes.execute(klineCacheKey(), () =>
    marketApi.kline({
      market: market.value,
      symbol: symbol.value,
      period: period.value,
      limit: 500,
      adjust: adjust.value,
    }),
  )
}

async function loadQuote() {
  if (!symbol.value) return
  await quoteRes.execute(`detail.quote.${symbolCacheKey()}`, () =>
    marketApi.quote(market.value, symbol.value),
  )
}

async function loadOrderbook() {
  if (!symbol.value) return
  await orderbookRes.execute(`detail.book.${symbolCacheKey()}`, () =>
    marketApi.orderbook(market.value, symbol.value, 5),
  )
}

function load() {
  if (!symbol.value) return
  void loadKline()
  void loadQuote()
  void loadOrderbook()
}

/** 基本面数据单独取数：慢的是它（首次几秒），不该拖住 K 线与五档的渲染。 */
async function loadStock() {
  if (!isAshareStock.value) {
    stockRes.invalidate()
    stock.value = null
    stockRes.loading.value = false
    return
  }
  const currentSymbol = symbol.value
  await stockRes.execute(`detail.stock.${currentSymbol}`, () =>
    ashareApi.stockDetail(currentSymbol),
  )
}

async function addToWatchlist() {
  try {
    await watchlist.add({
      market: market.value,
      symbol: symbol.value,
      name: title.value,
    })
    ElMessage.success(`已加入自选：${symbol.value}`)
  } catch (err) {
    ElMessage.error((err as { message?: string }).message ?? '加入自选失败')
  }
}

function backToMarkets() {
  void router.push({ path: '/markets', query: { market: market.value, symbol: symbol.value } })
}

function syncRealtimeSubscription() {
  unsubscribeRealtime?.()
  unsubscribeRealtimeBook?.()
  unsubscribeRealtime = symbol.value ? realtime.subscribe(market.value, symbol.value) : null
  unsubscribeRealtimeBook = symbol.value
    ? realtime.subscribeOrderbook(market.value, symbol.value, 5)
    : null
}

function applyChartPreference(): void {
  const preference = readWorkspace<ChartPreference | null>(
    chartPreferenceKey.value,
    null,
    (value): value is ChartPreference | null => (
      value === null
      || (
        typeof value === 'object'
        && ['1m', '5m', '15m', '30m', '60m', '1d', '1w'].includes(String((value as ChartPreference).period))
        && ['qfq', 'hfq', 'none'].includes(String((value as ChartPreference).adjust))
      )
    ),
  )
  period.value = preference?.period ?? '1d'
  adjust.value = preference?.adjust ?? 'qfq'
}

function saveChartPreference(): void {
  const saved = writeWorkspace(chartPreferenceKey.value, {
    period: period.value,
    adjust: adjust.value,
  } satisfies ChartPreference)
  if (!saved && !chartStorageWarningShown) {
    chartStorageWarningShown = true
    ElMessage.warning('浏览器本地存储不可用，图表周期仅保留在本次会话')
  }
}

watch([symbol, market], () => {
  suppressChartWatch = true
  applyChartPreference()
  suppressChartWatch = false
  hydrateFromCache()
  load()
  void loadStock()
  syncRealtimeSubscription()
})
watch(period, () => {
  if (suppressChartWatch) return
  saveChartPreference()
  void loadKline()
})
watch(adjust, () => {
  if (suppressChartWatch) return
  saveChartPreference()
  void loadKline()
})
onMounted(() => {
  hydrateFromCache()
  load()
  void loadStock()
  syncRealtimeSubscription()
  unsubscribeDataEvents = onDatasetChange((event) => {
    if (
      matchesDataset(event, {
        market: market.value,
        symbol: symbol.value,
        period: period.value,
        adjust: adjust.value,
      })
    ) {
      void loadKline()
    }
  })
})
onUnmounted(() => {
  unsubscribeDataEvents?.()
  unsubscribeRealtime?.()
  unsubscribeRealtimeBook?.()
})
</script>

<template>
  <div class="detail-page page-stack">
    <DetailHeader
      :title="title"
      :subtitle="symbol"
      :tag="`${MARKET_LABELS[market] ?? market} · 品种详情`"
      back="/markets"
    >
      <span v-if="kline?.source" class="as-of">数据源 {{ kline.source }}</span>
      <el-button @click="backToMarkets">
        <el-icon><TrendCharts /></el-icon>在行情中心查看
      </el-button>
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
      <el-button @click="addToWatchlist">
        <el-icon><Star /></el-icon>加入自选
      </el-button>
    </DetailHeader>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />

    <QuoteHeader :quote="liveQuote" :loading="quoteLoading && !liveQuote" />

    <div class="grid" :style="detailGridStyle">
      <el-card id="chart-workspace" shadow="never">
        <template #header>
          <div class="card-head">
            <span class="section-title">K 线 · {{ period }}</span>
            <span class="muted">
              {{ bars.length }} 根 K 线
              <template v-if="kline?.data_as_of"> · 数据截止 {{ dateTime(kline.data_as_of) }}</template>
            </span>
            <el-tag
              v-if="kline?.freshness"
              size="small"
              effect="plain"
              :type="kline.freshness === 'current' ? 'success' : kline.freshness === 'stale' ? 'warning' : 'info'"
            >
              {{
                kline.freshness === 'current'
                  ? '数据已更新至最近交易日'
                  : kline.freshness === 'stale'
                    ? '数据不是最近交易日'
                    : '新鲜度待确认'
              }}
            </el-tag>
          </div>
        </template>
        <KLineChart
          :bars="bars"
          :name="title"
          height="520px"
          :loading="klineLoading && !bars.length"
          :period="period"
          :adjust="adjust"
          show-period-control
          show-adjust-control
          :persist-key="`${market}.${symbol}`"
          @update:period="period = $event"
          @update:adjust="adjust = $event"
        />
      </el-card>

      <ResizableDivider
        v-model="detailRailWidth"
        :min="280"
        :max="480"
        edge="right"
        label="调整盘口和基本面栏宽度"
        storage-key="layout.detailRail"
        :default-value="360"
        aria-controls="detail-rail"
      />

      <div id="detail-rail" class="side">
        <OrderBookPanel :book="liveOrderbook" />
        <section class="rail-insight" aria-label="K 线区间概览">
          <div class="insight-head">
            <span>区间概览</span>
            <span v-if="technicalRange" class="muted">近 {{ technicalRange.count }} 根</span>
          </div>

          <template v-if="technicalRange">
            <div class="range-summary">
              <span>区间涨跌</span>
              <strong :class="tone(technicalRange.changePct)">{{ pct(technicalRange.changePct) }}</strong>
            </div>
            <div
              class="range-track"
              role="img"
              :aria-label="`当前价位于区间 ${technicalRange.position.toFixed(0)}%`"
            >
              <span class="range-low" />
              <span
                class="range-current"
                :style="{ left: `${technicalRange.position}%` }"
                :title="`最新价 ${fmt(technicalRange.latest)}`"
              />
            </div>
            <div class="range-values">
              <span>{{ fmt(technicalRange.low) }}</span>
              <span>{{ fmt(technicalRange.high) }}</span>
            </div>

            <div class="insight-grid">
              <div>
                <label>区间最高</label>
                <strong>{{ fmt(technicalRange.high) }}</strong>
              </div>
              <div>
                <label>区间最低</label>
                <strong>{{ fmt(technicalRange.low) }}</strong>
              </div>
              <div>
                <label>最新量能</label>
                <strong>{{ technicalRange.volumeRatio.toFixed(2) }}×</strong>
              </div>
              <div>
                <label>区间中位</label>
                <strong>{{ fmt((technicalRange.high + technicalRange.low) / 2) }}</strong>
              </div>
            </div>

            <div class="insight-foot">
              {{ dateTime(technicalRange.start, false) }} — {{ dateTime(technicalRange.end, false) }}
            </div>
          </template>
          <el-empty v-else :image-size="42" description="暂无区间数据" />
        </section>
      </div>
    </div>

    <template v-if="isAshareStock">
      <el-alert
        v-if="issues.length"
        type="warning"
        :closable="false"
        show-icon
        title="以下区块本次未获取到，其余仍正常展示"
      >
        <ul class="issue-list">
          <li v-for="[key, message] in issues" :key="key">{{ key }}：{{ message }}</li>
        </ul>
      </el-alert>

      <section class="terminal-panel fundamentals">
        <el-tabs v-model="detailTab" class="fundamental-tabs">
          <el-tab-pane label="资金流" name="fund-flow" lazy>
            <StockFundFlowPanel :fund-flow="stock?.fund_flow ?? null" :loading="stockLoading" />
          </el-tab-pane>
          <el-tab-pane label="财务信息" name="financial" lazy>
            <StockFinancialPanel :financial="stock?.financial ?? null" :loading="stockLoading" />
          </el-tab-pane>
          <el-tab-pane label="公司简况" name="profile" lazy>
            <StockProfilePanel :profile="stock?.profile ?? null" :loading="stockLoading" />
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>

    <el-alert
      v-else
      type="info"
      :closable="false"
      show-icon
      :title="`${MARKET_LABELS[market] ?? market} 暂无公司简况 / 财务 / 资金流口径，仅展示行情数据`"
    />
  </div>
</template>

<style scoped>
.detail-page {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

.section-title {
  font-size: 14px;
  font-weight: 600;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.muted,
.as-of {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 7px var(--detail-rail-width, 360px);
  gap: 0;
  align-items: stretch;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.side {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  background: var(--qp-panel);
}

.grid > :deep(.el-card),
.side > :deep(.el-card) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.rail-insight {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 210px;
  padding: 8px 12px;
  background: var(--qp-panel);
}

.insight-head,
.range-summary,
.range-values {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.insight-head {
  font-size: 13px;
  color: var(--qp-text-2);
}

.range-summary {
  margin-top: 6px;
  color: var(--qp-muted);
  font-size: 12px;
}

.range-summary strong {
  font-family: var(--qp-font-data);
  font-size: 18px;
  font-variant-numeric: tabular-nums;
}

.range-track {
  position: relative;
  height: 6px;
  margin-top: 6px;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--qp-down-soft), var(--qp-panel-2), var(--qp-up-soft));
}

.range-track::before {
  position: absolute;
  inset: 2px 0;
  content: '';
  border-radius: inherit;
  background: var(--qp-border-2);
}

.range-low {
  position: absolute;
  inset: 1px 0;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--qp-down), var(--qp-muted-2) 50%, var(--qp-up));
  opacity: 0.55;
}

.range-current {
  position: absolute;
  top: 50%;
  width: 12px;
  height: 12px;
  border: 2px solid var(--qp-panel);
  border-radius: 50%;
  background: var(--qp-text);
  box-shadow: 0 0 0 1px var(--qp-border-2);
  transform: translate(-50%, -50%);
}

.range-values {
  margin-top: 6px;
  color: var(--qp-muted-2);
  font-family: var(--qp-font-data);
  font-size: var(--qp-font-caption);
  font-variant-numeric: tabular-nums;
}

.insight-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  margin-top: 7px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  overflow: hidden;
  background: var(--qp-border);
}

.insight-grid > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 4px 10px;
  background: var(--qp-panel);
}

.insight-grid label {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.insight-grid strong {
  overflow: hidden;
  color: var(--qp-text-2);
  font-family: var(--qp-font-data);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.insight-foot {
  margin-top: auto;
  padding-top: 8px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  font-variant-numeric: tabular-nums;
}

.rail-insight :deep(.el-empty) {
  margin: auto 0;
  padding: 0;
}

.fundamentals {
  padding: 0 14px 14px;
}

.fundamental-tabs :deep(.el-tabs__header) {
  margin: 0 -14px 12px;
  padding: 0 14px;
  background: var(--qp-panel-2);
}

.fundamental-tabs :deep(.el-tabs__content) {
  overflow: visible;
}

.fundamental-tabs :deep(.el-card) {
  border: 0;
  box-shadow: none;
}

.issue-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
}

@media (max-width: 1180px) {
  .grid {
    grid-template-columns: 1fr;
  }

  .grid :deep(.panel-resizer) {
    display: none;
  }
}

@media (min-width: 761px) and (max-width: 1180px) {
  .side {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rail-insight {
    min-height: 100%;
  }
}
</style>
