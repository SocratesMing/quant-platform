<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { marketApi } from '@/api'
import DataFreshness from '@/components/DataFreshness.vue'
import DataStorePanel from '@/components/DataStorePanel.vue'
import SyncPanel from '@/components/SyncPanel.vue'
import { useAppStore } from '@/stores/app'
import { useRealtimeStore } from '@/stores/realtime'
import { useWatchlistStore } from '@/stores/watchlist'
import { MARKET_ORDER, marketPresentation } from '@/utils/markets'
import { summarizeMarketPulse } from '@/utils/marketPulse'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { MarketKey, QuoteSnapshot } from '@/types'

const router = useRouter()
const app = useAppStore()
const realtime = useRealtimeStore()
const watchlist = useWatchlistStore()

const snapshots = ref<Record<string, QuoteSnapshot[]>>({})
const snapshotErrors = ref<Record<string, number>>({})
const selectedMarket = ref<MarketKey>('a_share')
const loading = ref(true)
const addingSymbol = ref('')
const snapshotUpdatedAt = ref<number | null>(null)
let realtimeUnsubscribers: Array<() => void> = []
let releasePageRefresh: (() => void) | null = null

const liveSnapshots = computed(() =>
  Object.fromEntries(
    Object.entries(snapshots.value).map(([market, quotes]) => [
      market,
      quotes.map((quote) => realtime.quoteFor(market as MarketKey, quote.symbol) ?? quote),
    ]),
  ),
)

const visibleMarkets = computed(() => {
  const configured = new Set(app.systemInfo?.markets ?? MARKET_ORDER)
  return MARKET_ORDER.filter((market) => configured.has(market)).map((market) => ({
    key: market,
    presentation: marketPresentation(market),
    quotes: liveSnapshots.value[market] ?? [],
    failed: snapshotErrors.value[market] ?? 0,
  }))
})

const activeMarket = computed(() =>
  visibleMarkets.value.find((market) => market.key === selectedMarket.value)
  ?? visibleMarkets.value[0]
  ?? null,
)

const activeStats = computed(() => summarizeMarketPulse(activeMarket.value?.quotes ?? []))
const breadthTone = computed(() => {
  if (activeStats.value.upPct > 50) return 'up'
  if (activeStats.value.upPct < 50) return 'down'
  return ''
})

const quoteCount = computed(() =>
  visibleMarkets.value.reduce((total, market) => total + market.quotes.length, 0),
)

function fmt(value: number | undefined, digits = 2): string {
  if (value === undefined) return '--'
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function pct(value: number | undefined): string {
  if (value === undefined) return '--'
  return `${value >= 0 ? '+' : ''}${fmt(value)}%`
}

function tone(value: number | undefined): 'up' | 'down' | 'default' {
  if ((value ?? 0) > 0) return 'up'
  if ((value ?? 0) < 0) return 'down'
  return 'default'
}

function syncSubscriptions(): void {
  realtimeUnsubscribers.forEach((unsubscribe) => unsubscribe())
  realtimeUnsubscribers = []
  for (const quotes of Object.values(snapshots.value)) {
    for (const quote of quotes) {
      realtimeUnsubscribers.push(realtime.subscribe(quote.market, quote.symbol))
    }
  }
}

async function loadSnapshots(): Promise<boolean> {
  loading.value = true
  let successfulMarkets = 0
  try {
    await Promise.all(
      MARKET_ORDER.map(async (key) => {
        try {
          const data = await marketApi.snapshot(key, 5)
          const valid = data.quotes.filter((item) => item.status !== 'error')
          snapshots.value = { ...snapshots.value, [key]: valid }
          successfulMarkets += 1
          snapshotErrors.value = {
            ...snapshotErrors.value,
            [key]: data.quotes.length - valid.length,
          }
        } catch {
          snapshotErrors.value = { ...snapshotErrors.value, [key]: 5 }
        }
      }),
    )
    if (!visibleMarkets.value.some((market) => market.key === selectedMarket.value)) {
      selectedMarket.value = visibleMarkets.value[0]?.key ?? 'a_share'
    }
    if (successfulMarkets) snapshotUpdatedAt.value = Date.now()
    syncSubscriptions()
  } finally {
    loading.value = false
  }
  return successfulMarkets > 0
}

function openMarket(market: MarketKey): void {
  void router.push({ path: '/markets', query: { market } })
}

function openSymbol(market: MarketKey, quote: QuoteSnapshot): void {
  void router.push({
    path: `/detail/stock/${quote.symbol}`,
    query: { market, name: quote.name },
  })
}

async function quickAdd(market: MarketKey, quote: QuoteSnapshot): Promise<void> {
  if (addingSymbol.value) return
  addingSymbol.value = quote.symbol
  try {
    await watchlist.add({ market, symbol: quote.symbol, name: quote.name })
    ElMessage.success(`已加入自选：${quote.symbol}`)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '加入自选失败')
  } finally {
    addingSymbol.value = ''
  }
}

onMounted(async () => {
  releasePageRefresh = registerPageRefresh(async () => {
    if (!(await loadSnapshots())) throw new Error('行情快照刷新失败')
  })
  await app.bootstrap()
  await loadSnapshots()
})

onUnmounted(() => {
  releasePageRefresh?.()
  realtimeUnsubscribers.forEach((unsubscribe) => unsubscribe())
  realtimeUnsubscribers = []
})
</script>

<template>
  <div class="dashboard page-stack">
    <section class="pulse-board" aria-label="市场脉搏">
      <div class="pulse-hero" :class="breadthTone">
        <div class="pulse-head">
          <span class="pulse-label">样本上涨占比</span>
          <span class="pulse-market-pill">{{ activeMarket?.presentation.label ?? '市场' }}</span>
        </div>
        <strong class="pulse-value data-value" :class="breadthTone">
          {{ activeStats.total ? `${activeStats.upPct.toFixed(0)}%` : '--' }}
        </strong>
        <span class="pulse-context">
          {{ activeStats.total }} 个默认样本 · 平均涨跌幅 {{ pct(activeStats.average) }}
        </span>
        <div v-if="activeStats.total" class="pulse-breadth-bar" aria-hidden="true">
          <i class="seg-up" :style="{ width: `${activeStats.upPct}%` }" />
          <i class="seg-down" :style="{ width: `${activeStats.downPct}%` }" />
        </div>
      </div>

      <div class="pulse-stats">
        <div>
          <span>上涨</span>
          <strong class="up data-value">{{ activeStats.up }}</strong>
        </div>
        <div>
          <span>下跌</span>
          <strong class="down data-value">{{ activeStats.down }}</strong>
        </div>
        <div>
          <span>平盘</span>
          <strong class="data-value">{{ activeStats.flat }}</strong>
        </div>
        <div class="leader">
          <span>样本领涨</span>
          <strong>{{ activeStats.leader?.name || '--' }}</strong>
          <small class="mono">{{ pct(activeStats.leader?.change_pct) }}</small>
        </div>
      </div>

      <nav class="market-switch" role="tablist" aria-label="切换市场">
        <button
          v-for="market in visibleMarkets"
          :key="market.key"
          type="button"
          role="tab"
          :aria-selected="market.key === selectedMarket"
          :class="{ active: market.key === selectedMarket }"
          @click="selectedMarket = market.key"
        >
          <span>{{ market.presentation.label }}</span>
          <small>{{ market.quotes.length }} 个样本</small>
        </button>
      </nav>
    </section>

    <div class="dashboard-grid">
      <section class="terminal-panel quote-panel">
        <header class="terminal-panel__header">
          <div class="quote-heading">
            <div>
              <div class="terminal-panel__title">
                {{ activeMarket?.presentation.label ?? '市场' }}行情
                <span
                  class="status-dot"
                  :class="
                    app.offline || activeMarket?.failed || !activeMarket?.quotes.length
                      ? 'warning'
                      : 'success'
                  "
                />
              </div>
              <div class="terminal-panel__meta">
                {{ quoteCount }} 个快照 · 点击标的进入图表
                <DataFreshness
                  :updated-at="snapshotUpdatedAt"
                  :loading="loading"
                  :stale="Boolean(activeMarket?.failed)"
                />
              </div>
            </div>
            <div class="quote-actions">
              <el-button size="small" :loading="loading" @click="loadSnapshots">
                <el-icon><Refresh /></el-icon>刷新快照
              </el-button>
              <el-button
                v-if="activeMarket"
                size="small"
                type="primary"
                plain
                @click="openMarket(activeMarket.key)"
              >
                打开行情中心
                <el-icon><ArrowRight /></el-icon>
              </el-button>
            </div>
          </div>
        </header>

        <div v-if="loading && !activeMarket?.quotes.length" class="quote-skeleton" aria-busy="true">
          <div v-for="index in 5" :key="index" class="skeleton-row">
            <span /><span /><span /><span /><span />
          </div>
        </div>

        <div v-else-if="activeMarket?.quotes.length" class="table-scroll">
          <div class="quote-table" role="table" aria-label="市场快照">
            <div class="quote-columns" role="row">
              <span role="columnheader">代码</span>
              <span role="columnheader">名称</span>
              <span role="columnheader">最新价</span>
              <span role="columnheader">涨跌幅</span>
              <span role="columnheader">今开</span>
              <span role="columnheader">最高</span>
              <span role="columnheader">最低</span>
              <span role="columnheader" aria-label="操作" />
            </div>
            <div
              v-for="quote in activeMarket.quotes"
              :key="quote.symbol"
              class="quote-row"
              role="row"
              tabindex="0"
              @click="openSymbol(activeMarket.key, quote)"
              @keydown.enter.prevent="openSymbol(activeMarket.key, quote)"
              @keydown.space.prevent="openSymbol(activeMarket.key, quote)"
            >
              <span class="symbol" role="cell"><span class="code-badge">{{ quote.symbol }}</span></span>
              <span class="name" role="cell">{{ quote.name || '--' }}</span>
              <span class="price data-value" role="cell">
                {{ fmt(quote.price, quote.price < 10 ? 4 : 2) }}
              </span>
              <span class="change" role="cell">
                <span class="pct-badge" :class="tone(quote.change_pct)">{{ pct(quote.change_pct) }}</span>
              </span>
              <span class="secondary data-value" role="cell">{{ fmt(quote.open) }}</span>
              <span class="secondary data-value" role="cell">{{ fmt(quote.high) }}</span>
              <span class="secondary data-value" role="cell">{{ fmt(quote.low) }}</span>
              <span class="row-action" role="cell">
                <el-button
                  link
                  size="small"
                  :loading="addingSymbol === quote.symbol"
                  :aria-label="`将 ${quote.name || quote.symbol} 加入自选`"
                  title="加入自选"
                  @click.stop="quickAdd(activeMarket.key, quote)"
                >
                  <el-icon><Star /></el-icon>
                </el-button>
              </span>
            </div>
          </div>
        </div>

        <el-empty v-else description="当前市场暂无可用快照">
          <el-button size="small" @click="loadSnapshots">重新获取</el-button>
        </el-empty>

        <footer v-if="activeMarket?.failed" class="quote-error">
          {{ activeMarket.failed }} 个品种本次取数失败，其余行情仍可查看
        </footer>
      </section>

      <aside class="terminal-panel system-panel">
        <header class="terminal-panel__header">
          <div class="terminal-panel__title">
            数据管线
            <span class="status-dot" :class="app.offline ? 'warning' : 'success'" />
          </div>
          <span class="terminal-panel__meta">{{ app.offline ? '本地演示' : app.dataMode }}</span>
        </header>
        <div class="system-stack">
          <SyncPanel />
          <DataStorePanel />
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.dashboard {
  gap: 12px;
}

.pulse-board {
  display: grid;
  grid-template-columns: 240px minmax(400px, 1fr) minmax(360px, 0.9fr);
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.pulse-hero {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  justify-content: center;
  padding: 14px 16px;
  border-right: 1px solid var(--qp-border);
  background: linear-gradient(135deg, color-mix(in srgb, var(--qp-accent) 7%, var(--qp-panel)), var(--qp-panel));
}

.pulse-hero.up {
  background: linear-gradient(135deg, color-mix(in srgb, var(--qp-up) 10%, var(--qp-panel)), var(--qp-panel));
  box-shadow: inset 3px 0 0 var(--qp-up);
}

.pulse-hero.down {
  background: linear-gradient(135deg, color-mix(in srgb, var(--qp-down) 10%, var(--qp-panel)), var(--qp-panel));
  box-shadow: inset 3px 0 0 var(--qp-down);
}

.pulse-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.pulse-market-pill {
  padding: 1px 6px;
  border: 1px solid var(--qp-border-2);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-panel-3);
  color: var(--qp-text-2);
  font-size: 11px;
  font-weight: 500;
}

.pulse-label {
  color: var(--qp-muted);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.03em;
}

.pulse-value {
  margin: 4px 0 2px;
  color: var(--qp-text);
  font-size: 32px;
  font-weight: 700;
  line-height: 1.08;
  letter-spacing: -0.03em;
}

.pulse-breadth-bar {
  display: flex;
  height: 4px;
  margin-top: 8px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--qp-panel-2);
}

.pulse-breadth-bar .seg-up {
  display: block;
  height: 100%;
  background: var(--qp-up);
}

.pulse-breadth-bar .seg-down {
  display: block;
  height: 100%;
  margin-left: auto;
  background: var(--qp-down);
}

.pulse-value.up {
  color: var(--qp-up);
}

.pulse-value.down {
  color: var(--qp-down);
}

.pulse-context {
  overflow: hidden;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pulse-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(76px, 0.65fr)) minmax(150px, 1.2fr);
  align-items: stretch;
  border-right: 1px solid var(--qp-border);
}

.pulse-stats > div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  justify-content: center;
  gap: 1px;
  padding: 10px 12px;
  border-right: 1px solid var(--qp-border);
}

.pulse-stats > div:last-child {
  border-right: 0;
}

.pulse-stats span,
.pulse-stats small {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.4;
}

.pulse-stats strong {
  overflow: hidden;
  color: var(--qp-text);
  font-size: 22px;
  font-weight: 500;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pulse-stats .leader strong {
  font-size: 14px;
}

.pulse-stats .up {
  color: var(--qp-up);
}

.pulse-stats .down {
  color: var(--qp-down);
}

.market-switch {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  align-content: stretch;
  padding: 6px;
}

.market-switch button {
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 2px;
  min-height: 46px;
  padding: 5px 9px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.market-switch button:hover {
  background: var(--qp-panel-2);
}

.market-switch button.active {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
}

.market-switch span {
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-switch small {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.4;
}

.dashboard-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}

.quote-heading {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.quote-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.quote-table {
  min-width: 760px;
}

.quote-columns,
.quote-row {
  display: grid;
  grid-template-columns: 88px minmax(130px, 1fr) 94px 88px 82px 82px 82px 42px;
  align-items: center;
  gap: 8px;
}

.quote-columns {
  height: 34px;
  padding: 0 12px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.quote-columns span:nth-child(n + 3) {
  text-align: right;
}

.quote-row {
  min-height: 40px;
  padding: 5px 12px;
  border-bottom: 1px solid var(--qp-border);
  color: var(--qp-text-2);
  font-size: 12px;
  cursor: pointer;
  transition: background-color 80ms var(--qp-ease-out);
}

.quote-row:last-child {
  border-bottom: 0;
}

.quote-row:hover,
.quote-row:focus-visible {
  background: var(--qp-panel-2);
}

.quote-row:focus-visible {
  outline: 1px solid var(--qp-focus);
  outline-offset: -2px;
}

.symbol {
  color: var(--qp-accent-text);
}

.name {
  overflow: hidden;
  color: var(--qp-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.price,
.change,
.secondary,
.quote-columns span:nth-child(n + 3) {
  text-align: right;
}

.price {
  color: var(--qp-text);
}

.change.up {
  color: var(--qp-up);
}

.change.down {
  color: var(--qp-down);
}

.secondary {
  color: var(--qp-muted);
}

.row-action {
  display: flex;
  justify-content: flex-end;
  opacity: 0;
  transition: opacity var(--qp-duration-fast) var(--qp-ease-out);
}

.quote-row:hover .row-action,
.quote-row:focus-within .row-action {
  opacity: 1;
}

.quote-skeleton {
  padding: 8px 12px;
}

.skeleton-row {
  display: grid;
  grid-template-columns: 80px 1fr 80px 70px 60px;
  gap: 16px;
  height: 40px;
  align-items: center;
  border-bottom: 1px solid var(--qp-border);
}

.skeleton-row span {
  height: 10px;
  border-radius: 2px;
  background: var(--qp-panel-2);
  animation: skeleton-pulse 1.4s ease-in-out infinite;
}

.skeleton-row span:nth-child(2) {
  max-width: 120px;
}

.quote-error {
  padding: 7px 12px;
  border-top: 1px solid var(--qp-border);
  color: var(--qp-warning);
  font-size: var(--qp-font-caption);
}

.system-stack {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  align-items: stretch;
  background: var(--qp-border);
}

.system-stack :deep(.el-card) {
  height: 100%;
  border: 0;
  border-radius: 0;
}

@keyframes skeleton-pulse {
  50% {
    opacity: 0.48;
  }
}

@media (max-width: 1280px) {
  .pulse-board {
    grid-template-columns: 230px minmax(0, 1fr);
  }

  .market-switch {
    grid-column: 1 / -1;
    grid-template-columns: repeat(6, minmax(0, 1fr));
    border-top: 1px solid var(--qp-border);
  }

  .market-switch button {
    min-height: 38px;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
  }

  .pulse-stats {
    border-right: 0;
  }
}

@media (max-width: 1040px) {
  .system-stack {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .pulse-board {
    grid-template-columns: 1fr;
  }

  .pulse-hero,
  .pulse-stats {
    border-right: 0;
    border-bottom: 1px solid var(--qp-border);
  }

  .pulse-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .pulse-stats > div:nth-child(2) {
    border-right: 0;
  }

  .pulse-stats > div:nth-child(-n + 2) {
    border-bottom: 1px solid var(--qp-border);
  }

  .market-switch {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .market-switch button {
    min-height: 44px;
    flex-direction: column;
    align-items: flex-start;
    justify-content: center;
  }

  .quote-heading {
    align-items: flex-start;
    flex-direction: column;
  }

  .quote-actions {
    width: 100%;
    flex-wrap: wrap;
  }

  .row-action {
    opacity: 1;
  }

  .quote-table {
    min-width: 0;
  }

  .quote-columns,
  .quote-row {
    grid-template-columns: 82px minmax(0, 1fr) 82px 74px 36px;
    gap: 6px;
  }

  .quote-columns span:nth-child(5),
  .quote-columns span:nth-child(6),
  .quote-columns span:nth-child(7),
  .quote-row span:nth-child(5),
  .quote-row span:nth-child(6),
  .quote-row span:nth-child(7) {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .skeleton-row span {
    animation: none;
  }
}
</style>
