<script setup lang="ts">
/**
 * 回测报告页：`/backtests/{run_id}`。
 *
 * 内容依次为
 * 1. 评测指标（总损益、夏普、回撤……）
 * 2. 收益曲线与回撤
 * 3. 标的 K 线 + 买卖点标注（成交明细反推买卖点）
 * 4. 成交订单列表
 * 5. 回测日志
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { marketApi } from '@/api'
import { useBacktestStore } from '@/stores/backtest'
import BacktestForm from '@/components/BacktestForm.vue'
import DetailHeader from '@/components/DetailHeader.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import KLineChart from '@/components/KLineChart.vue'
import MetricCard from '@/components/MetricCard.vue'
import PublishSimulationDrawer from '@/components/PublishSimulationDrawer.vue'
import RunMonitor from '@/components/RunMonitor.vue'
import { barTime, compact, dateTime, fmt, tone } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { BacktestRequest, KlineBar, KlineMarker, MarketKey } from '@/types'

const props = defineProps<{ id: number }>()

const store = useBacktestStore()
const router = useRouter()
const result = computed(() => store.result)

const loading = ref(false)
const loadError = ref('')
const activeReportTab = ref<'equity' | 'kline' | 'trades' | 'logs'>('equity')

const bars = ref<KlineBar[]>([])
const barsName = ref('')
const barsSource = ref('')
const barsLoading = ref(false)
const barsError = ref('')

const rerunVisible = ref(false)
const publishVisible = ref(false)
let resultRequestId = 0
let barsRequestId = 0
let releasePageRefresh: (() => void) | null = null

const engineFallback = computed(
  () => (result.value?.logs ?? []).find((line) => line.includes('回退')) ?? '',
)
const isPortfolio = computed(
  () =>
    result.value?.engine === 'portfolio' ||
    (result.value?.trades ?? []).some((trade) => Boolean(trade.symbol)),
)

/** 回测标的的 K 线根数：按净值曲线长度取，保证买卖点落在同一段区间里。 */
const klineLimit = computed(() => {
  const count = result.value?.equity_curve?.length ?? 0
  return Math.min(5000, Math.max(250, Math.round(count * 1.15) + 40))
})

function percent(value: number | undefined, digits = 2): string {
  return `${((value ?? 0) * 100).toFixed(digits)}%`
}

function amount(value: number | undefined): string {
  return (value ?? 0).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

function directionText(value: string): string {
  return value === 'short' ? '空' : '多'
}

const exitReasonText: Record<string, string> = {
  signal: '信号平仓',
  stop_loss: '止损',
  take_profit: '止盈',
  trailing_stop: '移动止损',
  end: '区间结束',
  end_of_data: '区间结束',
  timeout: '超时',
}

const equityForChart = computed(() =>
  (result.value?.equity_curve ?? []).map((point) => ({
    ...point,
    benchmark: point.benchmark * (result.value?.metrics.initial_capital ?? 1),
  })),
)

/** 成交明细反推的买卖点：开仓记一次、平仓记一次，多头开=买、空头开=卖。 */
const allMarkers = computed<KlineMarker[]>(() => {
  const markers: KlineMarker[] = []
  for (const trade of result.value?.trades ?? []) {
    const long = trade.direction !== 'short'
    markers.push({
      time: trade.open_time,
      price: trade.open_price,
      side: long ? 'buy' : 'sell',
      text: `${long ? '买' : '卖'} ${fmt(trade.open_price)}`,
    })
    markers.push({
      time: trade.close_time,
      price: trade.close_price,
      side: long ? 'sell' : 'buy',
      text: `${long ? '卖' : '买'} ${fmt(trade.close_price)}`,
    })
  }
  return markers
})

const barTimes = computed(() => new Set(bars.value.map((bar) => String(bar.time))))
const markers = computed(() => allMarkers.value.filter((marker) => barTimes.value.has(marker.time)))
const hiddenMarkers = computed(() => allMarkers.value.length - markers.value.length)
const hasTradeSector = computed(() =>
  (result.value?.trades ?? []).some((trade) => Boolean(trade.sector && trade.sector.trim())),
)

const tradeStats = computed(() => {
  const trades = result.value?.trades ?? []
  const wins = trades.filter((trade) => trade.pnl > 0).length
  const losses = trades.filter((trade) => trade.pnl < 0).length
  return {
    total: trades.length,
    wins,
    losses,
    grossProfit: trades.filter((t) => t.pnl > 0).reduce((sum, t) => sum + t.pnl, 0),
    grossLoss: trades.filter((t) => t.pnl < 0).reduce((sum, t) => sum + t.pnl, 0),
  }
})

const defaultAdjust = (market: MarketKey) =>
  ['a_share', 'us_stock', 'hk_stock'].includes(market) ? 'qfq' : 'none'

async function loadResult() {
  const requestId = ++resultRequestId
  loading.value = true
  try {
    await store.loadResult(props.id)
    if (requestId === resultRequestId) loadError.value = ''
  } catch (error) {
    if (requestId === resultRequestId) {
      loadError.value = (error as { message?: string }).message ?? '回测记录读取失败'
    }
  } finally {
    if (requestId === resultRequestId) loading.value = false
  }
}

async function loadBars() {
  const requestId = ++barsRequestId
  const detail = result.value
  if (!detail || isPortfolio.value) {
    bars.value = []
    return
  }
  barsLoading.value = true
  try {
    const response = await marketApi.kline({
      market: detail.market,
      symbol: detail.symbol,
      period: detail.period,
      limit: klineLimit.value,
      adjust: defaultAdjust(detail.market),
    })
    if (requestId === barsRequestId) {
      bars.value = response.bars ?? []
      barsName.value = response.name
      barsSource.value = response.source
      barsError.value = ''
    }
  } catch (error) {
    if (requestId === barsRequestId) {
      bars.value = []
      barsError.value = (error as { message?: string }).message ?? 'K 线数据读取失败'
    }
  } finally {
    if (requestId === barsRequestId) barsLoading.value = false
  }
}

async function refresh() {
  await loadResult()
  if (!isPortfolio.value) await loadBars()
}

const rerunPreset = computed<Partial<BacktestRequest>>(() => {
  const detail = result.value
  if (!detail) return {}
  return {
    strategy_id: detail.strategy_id,
    market: detail.market,
    symbol: detail.symbol,
    period: detail.period,
    engine: detail.engine as BacktestRequest['engine'],
    params: { ...detail.params },
  }
})

async function onRerunDone(fresh: { run_id: number | null }) {
  rerunVisible.value = false
  await store.loadHistory({ page: 1 })
  // 复跑生成的是新的一条记录，直接跳到它的报告，避免 URL 与内容对不上
  if (fresh?.run_id && fresh.run_id !== props.id) {
    await router.push({ name: 'backtest-report', params: { id: fresh.run_id } })
  } else {
    await refresh()
  }
}

function onSimulationPublished(account: { id: number }) {
  void router.push({ path: '/runtime', query: { simulation: String(account.id) } })
}

watch(
  () => props.id,
  () => {
    void refresh()
  },
)

onMounted(() => {
  releasePageRefresh = registerPageRefresh(refresh)
  void refresh()
})
onUnmounted(() => {
  releasePageRefresh?.()
  resultRequestId += 1
  barsRequestId += 1
})
</script>

<template>
  <div class="report page-stack" v-loading="loading">
    <DetailHeader
      :title="result?.name || `回测 #${props.id}`"
      :subtitle="result ? `${result.market}/${result.symbol} · ${result.period} · ${result.engine}` : ''"
      tag="回测报告"
      back="/backtests"
    >
      <span class="as-of">创建于 {{ dateTime(result?.created_at) || '--' }}</span>
      <el-button :disabled="!result" @click="rerunVisible = true">
        <el-icon><RefreshRight /></el-icon>重新回测
      </el-button>
      <el-button
        v-if="result?.strategy_id && result.status === 'success'"
        type="primary"
        plain
        @click="publishVisible = true"
      >
        <el-icon><Promotion /></el-icon>发布到仿真
      </el-button>
      <el-button :loading="loading || barsLoading" @click="refresh">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError">
      <el-button size="small" @click="refresh">重试</el-button>
    </el-alert>

    <template v-if="result">
      <el-alert
        v-if="result.error"
        type="error"
        :closable="false"
        show-icon
        :title="`回测未成功：${result.error}`"
      />
      <el-alert
        v-else-if="engineFallback"
        type="warning"
        :closable="false"
        show-icon
        :title="engineFallback"
      />

      <section class="terminal-panel report-overview">
        <header class="terminal-panel__header">
          <div class="terminal-panel__title">表现概览</div>
          <span class="terminal-panel__meta">
            初始资金 {{ amount(result.metrics.initial_capital) }} · 耗时
            {{ result.duration_ms.toFixed(0) }} ms
          </span>
        </header>
        <div class="report-metrics">
          <MetricCard
            label="总损益"
            :value="amount(result.metrics.final_equity - result.metrics.initial_capital)"
            :tone="tone(result.metrics.final_equity - result.metrics.initial_capital)"
            hint="期末权益 - 初始资金"
            primary
          />
          <MetricCard
            label="总收益率"
            :value="percent(result.metrics.total_return)"
            :tone="tone(result.metrics.total_return)"
          />
          <MetricCard
            label="年化收益"
            :value="percent(result.metrics.annual_return)"
            :tone="tone(result.metrics.annual_return)"
          />
          <MetricCard
            label="夏普比率"
            :value="result.metrics.sharpe_ratio.toFixed(3)"
            hint="年化，无风险利率 2%"
          />
          <MetricCard
            label="最大回撤"
            :value="percent(result.metrics.max_drawdown)"
            tone="down"
            hint="峰值到谷底的最大跌幅"
          />
        </div>

        <el-collapse class="secondary-metrics">
          <el-collapse-item title="查看完整评测指标" name="metrics">
            <div class="report-secondary-grid">
              <MetricCard label="基准收益" :value="percent(result.metrics.benchmark_return)" />
              <MetricCard
                label="超额收益"
                :value="percent(result.metrics.excess_return)"
                :tone="tone(result.metrics.excess_return)"
              />
              <MetricCard label="索提诺比率" :value="result.metrics.sortino_ratio.toFixed(3)" />
              <MetricCard label="卡玛比率" :value="result.metrics.calmar_ratio.toFixed(3)" />
              <MetricCard label="回撤持续" :value="result.metrics.max_drawdown_duration" unit="根" />
              <MetricCard label="年化波动" :value="percent(result.metrics.annual_volatility)" />
              <MetricCard label="胜率" :value="percent(result.metrics.win_rate)" />
              <MetricCard label="盈亏比" :value="result.metrics.profit_factor.toFixed(2)" />
              <MetricCard label="成交笔数" :value="result.metrics.trade_count" unit="笔" />
              <MetricCard label="平均持仓" :value="result.metrics.avg_holding_bars.toFixed(1)" unit="根" />
              <MetricCard label="换手率" :value="result.metrics.turnover.toFixed(2)" />
              <MetricCard label="总手续费" :value="amount(result.metrics.total_commission)" unit="元" />
              <MetricCard label="期末权益" :value="amount(result.metrics.final_equity)" unit="元" />
            </div>
          </el-collapse-item>
        </el-collapse>
      </section>

      <section class="terminal-panel report-detail">
        <el-tabs v-model="activeReportTab" class="report-tabs">
          <el-tab-pane label="收益与回撤" name="equity">
            <div class="tab-head">
              <span>{{ result.equity_curve.length }} 个净值点</span>
              <span>曲线支持滚轮缩放、拖动区间和悬停查看</span>
            </div>
            <EquityCurveChart :equity="equityForChart" height="400px" />
          </el-tab-pane>

          <el-tab-pane label="K 线与交易" name="kline" lazy>
            <div v-if="!isPortfolio">
              <div class="tab-head">
                <span>
                  {{ barsName || result.symbol }} · {{ result.period }} · {{ bars.length }} 根 K 线 ·
                  买卖点 {{ markers.length }}/{{ allMarkers.length }}
                </span>
                <span v-if="barsSource">数据源 {{ barsSource }}</span>
              </div>
              <el-alert
                v-if="barsError"
                type="warning"
                :closable="false"
                show-icon
                :title="`行情数据本次未获取到，买卖点暂时无法标注：${barsError}`"
              >
                <el-button size="small" @click="loadBars">重试</el-button>
              </el-alert>
              <el-alert
                v-else-if="hiddenMarkers > 0"
                type="info"
                :closable="false"
                show-icon
                :title="`有 ${hiddenMarkers} 个买卖点落在当前 K 线区间之外，已自动隐藏`"
              />
              <KLineChart
                :bars="bars"
                :markers="markers"
                :name="barsName || result.symbol"
                height="520px"
                :loading="barsLoading"
                :persist-key="`${result.market}.${result.symbol}.report`"
              />
            </div>
            <el-empty v-else description="组合回测没有单一标 K 线" />
          </el-tab-pane>

          <el-tab-pane :label="`成交 ${tradeStats.total}`" name="trades" lazy>
            <div class="tab-head">
              <span>
                盈利 {{ tradeStats.wins }} 笔 · 亏损 {{ tradeStats.losses }} 笔 · 毛盈利
                {{ amount(tradeStats.grossProfit) }} · 毛亏损 {{ amount(tradeStats.grossLoss) }}
              </span>
            </div>
            <el-table :data="result.trades" size="small" style="width: 100%">
              <el-table-column label="#" type="index" width="48" align="center" />
              <el-table-column label="开仓时间" min-width="106">
                <template #default="{ row }">{{ barTime(row.open_time) || '--' }}</template>
              </el-table-column>
              <el-table-column label="平仓时间" min-width="106">
                <template #default="{ row }">{{ barTime(row.close_time) || '--' }}</template>
              </el-table-column>
              <el-table-column label="方向" width="58" align="center">
                <template #default="{ row }">
                  <span :class="row.direction === 'short' ? 'down' : 'up'">
                    {{ directionText(row.direction) }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="标的" min-width="96">
                <template #default="{ row }">
                  <div class="trade-symbol">
                    <span class="code-badge">{{ row.symbol || result.symbol }}</span>
                  </div>
                  <div v-if="row.name" class="muted">{{ row.name }}</div>
                </template>
              </el-table-column>
              <el-table-column v-if="hasTradeSector" label="所属板块" min-width="110" show-overflow-tooltip>
                <template #default="{ row }">{{ row.sector || '--' }}</template>
              </el-table-column>
              <el-table-column label="开仓价" min-width="92" align="right">
                <template #default="{ row }">{{ fmt(row.open_price) }}</template>
              </el-table-column>
              <el-table-column label="平仓价" min-width="92" align="right">
                <template #default="{ row }">{{ fmt(row.close_price) }}</template>
              </el-table-column>
              <el-table-column label="数量" min-width="64" align="right">
                <template #default="{ row }">{{ fmt(row.size, 0) }}</template>
              </el-table-column>
              <el-table-column label="盈亏" min-width="96" align="right">
                <template #default="{ row }">
                  <span :class="row.pnl >= 0 ? 'up' : 'down'">{{ amount(row.pnl) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="收益率" min-width="96" align="right">
                <template #default="{ row }">
                  <span class="pct-badge" :class="row.return_pct >= 0 ? 'up' : 'down'">{{ percent(row.return_pct) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="手续费" min-width="72" align="right">
                <template #default="{ row }">{{ amount(row.commission) }}</template>
              </el-table-column>
              <el-table-column label="持仓" min-width="68" align="right">
                <template #default="{ row }">{{ row.holding_bars }} 根</template>
              </el-table-column>
              <el-table-column label="平仓原因" min-width="86" show-overflow-tooltip>
                <template #default="{ row }">{{ exitReasonText[row.exit_reason] ?? row.exit_reason ?? '--' }}</template>
              </el-table-column>
              <el-table-column label="成交额" min-width="88" align="right">
                <template #default="{ row }">{{ compact(row.open_price * row.size) }}</template>
              </el-table-column>
              <template #empty>
                <el-empty description="本次回测没有产生成交" :image-size="60" />
              </template>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="`日志 ${result.logs.length}`" name="logs" lazy>
            <RunMonitor
              :logs="result.logs"
              :elapsed-ms="result.duration_ms"
              :error="result.error ?? ''"
              title="运行输出"
            />
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>

    <el-empty v-else-if="!loading" description="没有找到这条回测记录" :image-size="90" />

    <el-drawer
      v-model="rerunVisible"
      title="重新回测"
      size="min(560px, 100vw)"
      :destroy-on-close="true"
    >
      <BacktestForm :preset="rerunPreset" @done="onRerunDone" />
    </el-drawer>

    <PublishSimulationDrawer
      v-model="publishVisible"
      :run="result"
      @published="onSimulationPublished"
    />
  </div>
</template>

<style scoped>
.report {
  display: flex;
  flex-direction: column;
}

.trade-symbol {
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.card-head .section-title {
  margin-bottom: 0;
}

.muted {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.as-of {
  font-size: 12px;
  color: var(--qp-muted-2);
}

.report-overview,
.report-detail {
  min-width: 0;
}

.report-metrics {
  display: grid;
  grid-template-columns: minmax(190px, 1.25fr) repeat(4, minmax(130px, 1fr));
  gap: 1px;
  padding: 1px;
  background: var(--qp-border);
}

.report-metrics :deep(.metric-card) {
  border: 0;
  border-radius: 0;
}

.secondary-metrics {
  border-top: 1px solid var(--qp-border);
  padding: 0 12px 8px;
}

.secondary-metrics :deep(.el-collapse-item__header) {
  height: 38px;
  border-bottom-color: var(--qp-border);
  background: transparent;
  color: var(--qp-muted);
  font-size: 12px;
}

.secondary-metrics :deep(.el-collapse-item__wrap) {
  border-bottom: 0;
  background: transparent;
}

.report-secondary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 1px;
  padding-bottom: 10px;
  background: var(--qp-border);
}

.report-secondary-grid :deep(.metric-card) {
  border: 0;
  border-radius: 0;
}

.report-detail {
  padding: 0 12px 12px;
}

.report-tabs :deep(.el-tabs__header) {
  margin: 0 -12px 12px;
  padding: 0 12px;
  background: var(--qp-panel-2);
}

.report-tabs :deep(.el-tabs__content) {
  overflow: visible;
}

.tab-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
  color: var(--qp-muted);
  font-size: 12px;
}

@media (max-width: 1080px) {
  .report-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .report-metrics {
    grid-template-columns: 1fr;
  }

  .tab-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }
}
</style>
