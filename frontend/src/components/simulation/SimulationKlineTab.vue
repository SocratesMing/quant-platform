<script setup lang="ts">
/**
 * 仿真策略详情 — 「K 线与买卖点」独立页签组件。
 *
 * 展示仿真关联品种的 K 线、多空持仓与买卖点（成交价 + 成交量），
 * 支持单标的与多标的组合仿真切换、周期切换、以及点击成交行定位 K 线。
 */
import { computed, nextTick, ref, watch } from 'vue'
import { runtimeApi } from '@/api'
import KLineChart from '@/components/KLineChart.vue'
import { barTime, dateTimeShort, fmt } from '@/utils/format'
import type {
  KlineMarker,
  Period,
  SimulationAccount,
  SimulationChartSymbol,
  SimulationKlineResponse,
  SimulationTradeMarker,
} from '@/types'

const props = defineProps<{
  account: SimulationAccount
  active: boolean
  initialSymbol?: string
}>()

const emit = defineEmits<{
  'open-stock': [string]
}>()

const klineData = ref<SimulationKlineResponse | null>(null)
const klineSymbol = ref(props.initialSymbol ?? '')
const klinePeriod = ref<Period>(props.account.period)
const klineLoading = ref(false)
const klineError = ref('')
const klineChartRef = ref<{
  focusTime: (time: string) => void
  resetView: () => void
  refreshLayout: (showLatest?: boolean) => void
} | null>(null)
let klineRequestId = 0

function n(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatTradePrice(price: number): string {
  const digits = price >= 100 ? 2 : price >= 10 ? 2 : price >= 1 ? 3 : 4
  return fmt(price, digits)
}

function formatTradeQuantity(quantity: number, unit = ''): string {
  const abs = Math.abs(quantity)
  if (abs >= 1e4 && unit !== '手') {
    return `${(abs / 1e4).toFixed(2).replace(/\.?0+$/, '')}万${unit}`
  }
  const formatted = Number.isInteger(abs)
    ? abs.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
    : abs.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
  return `${formatted}${unit}`
}

const klineSymbols = computed<SimulationChartSymbol[]>(() => klineData.value?.symbols ?? [])
const selectedSymbolInfo = computed<SimulationChartSymbol | null>(
  () => klineSymbols.value.find((item) => item.symbol === (klineData.value?.symbol || klineSymbol.value)) ?? null,
)
const rawTradeMarkers = computed<SimulationTradeMarker[]>(() => klineData.value?.markers ?? [])
const klineMarkers = computed<KlineMarker[]>(() =>
  rawTradeMarkers.value.map((item) => ({
    time: item.time,
    price: item.price,
    side: item.side,
    text: `${item.side === 'buy' ? '买' : '卖'} ${formatTradePrice(item.price)}`,
    subtext: formatTradeQuantity(item.quantity, item.unit),
  })),
)
const klineVisibleMarkerCount = computed(() => {
  const barSet = new Set((klineData.value?.bars ?? []).map((bar) => String(bar.time)))
  return rawTradeMarkers.value.filter((item) => barSet.has(item.time)).length
})
const marketQuantityUnit = computed(() => {
  const m = props.account.market
  if (m === 'futures') return '手'
  if (m === 'a_share' || m === 'hk_stock' || m === 'us_stock') return '股'
  return ''
})
const klineTradeSummary = computed(() => {
  let buyCount = 0
  let sellCount = 0
  let buyQty = 0
  let sellQty = 0
  let unit = marketQuantityUnit.value
  for (const item of rawTradeMarkers.value) {
    if (item.unit) unit = item.unit
    if (item.side === 'buy') {
      buyCount += 1
      buyQty += item.quantity
    } else {
      sellCount += 1
      sellQty += item.quantity
    }
  }
  return { buyCount, sellCount, buyQty, sellQty, unit }
})

async function load(
  symbolOverride?: string,
  periodOverride?: Period,
  silent = false,
): Promise<void> {
  const requestId = ++klineRequestId
  if (!silent) klineLoading.value = true
  klineError.value = ''
  const targetSymbol = (symbolOverride ?? klineSymbol.value).trim()
  const targetPeriod = periodOverride ?? klinePeriod.value ?? props.account.period ?? '1d'
  try {
    const response = await runtimeApi.kline(props.account.id, {
      symbol: targetSymbol || undefined,
      period: targetPeriod,
      limit: Math.max(500, Number(props.account.execution.history_bars ?? 500)),
    })
    if (requestId !== klineRequestId) return
    klineData.value = response
    if (response.symbol) klineSymbol.value = response.symbol
    klinePeriod.value = response.period
    if (props.active) {
      await nextTick()
      klineChartRef.value?.refreshLayout()
    }
  } catch (error) {
    if (requestId === klineRequestId) {
      klineError.value = (error as { message?: string }).message ?? '品种 K 线加载失败'
    }
  } finally {
    if (requestId === klineRequestId && !silent) klineLoading.value = false
  }
}

function onSymbolChange(nextSymbol: string): void {
  if (!nextSymbol || nextSymbol === klineSymbol.value) return
  klineSymbol.value = nextSymbol
  void load(nextSymbol, klinePeriod.value)
}

function onPeriodChange(nextPeriod: Period): void {
  if (nextPeriod === klinePeriod.value) return
  klinePeriod.value = nextPeriod
  void load(klineSymbol.value, nextPeriod)
}

function focusMarkerOnChart(marker: SimulationTradeMarker): void {
  klineChartRef.value?.focusTime(marker.time)
}

watch(
  () => props.account.id,
  () => {
    klineData.value = null
    klineSymbol.value = props.initialSymbol ?? ''
    klinePeriod.value = props.account.period
    klineError.value = ''
    if (props.active) void load(klineSymbol.value, klinePeriod.value)
  },
)

watch(
  () => props.initialSymbol,
  (next) => {
    const cleaned = String(next ?? '').trim()
    if (!cleaned) return
    klineSymbol.value = cleaned
    if (props.active) void load(cleaned, klinePeriod.value)
  },
)

watch(
  () => props.active,
  async (isActive) => {
    if (!isActive) return
    // 从其它标签页切回来：容器在隐藏期间为 0×0，先按当前尺寸重排并重绘，
    // 再静默拉一次最新 K 线，避免停留在旧可视区间或旧数据源。
    await nextTick()
    klineChartRef.value?.refreshLayout(true)
    if (!klineData.value || klineData.value.account_id !== props.account.id) {
      await load(klineSymbol.value, klinePeriod.value)
    } else {
      await load(klineSymbol.value, klinePeriod.value, true)
    }
  },
  { immediate: true },
)

defineExpose({
  refresh: (symbolOverride?: string) => load(symbolOverride ?? klineSymbol.value, klinePeriod.value),
  hasLoaded: () => klineData.value !== null,
})
</script>

<template>
  <div class="sim-kline-tab">
    <div class="kline-toolbar">
      <div class="kline-symbols">
        <template v-if="klineSymbols.length > 0 && klineSymbols.length <= 8">
          <button
            v-for="item in klineSymbols"
            :key="item.symbol"
            type="button"
            class="symbol-chip"
            :class="{ active: item.symbol === (klineData?.symbol || klineSymbol) }"
            @click="onSymbolChange(item.symbol)"
          >
            <strong>{{ item.symbol }}</strong>
            <span v-if="item.name && item.name !== item.symbol" class="chip-name">{{ item.name }}</span>
            <span
              v-if="Math.abs(item.position_quantity) > 1e-6"
              class="chip-badge"
              :class="item.position_quantity >= 0 ? 'up' : 'down'"
            >
              {{ item.position_quantity >= 0 ? '多' : '空' }} {{ formatTradeQuantity(item.position_quantity, klineTradeSummary.unit) }}
            </span>
            <span v-if="item.order_count > 0" class="chip-orders">{{ item.order_count }}笔</span>
          </button>
        </template>
        <el-select
          v-else-if="klineSymbols.length > 8"
          :model-value="klineData?.symbol || klineSymbol"
          filterable
          size="small"
          style="width: 280px"
          placeholder="选择或搜索关联品种"
          @update:model-value="onSymbolChange(String($event))"
        >
          <el-option
            v-for="item in klineSymbols"
            :key="item.symbol"
            :label="item.name && item.name !== item.symbol ? `${item.symbol} ${item.name}` : item.symbol"
            :value="item.symbol"
          >
            <div class="symbol-option">
              <span>
                <strong>{{ item.symbol }}</strong>
                <span v-if="item.name && item.name !== item.symbol" class="muted"> {{ item.name }}</span>
              </span>
              <span class="symbol-option__meta">
                <span v-if="Math.abs(item.position_quantity) > 1e-6" :class="item.position_quantity >= 0 ? 'up' : 'down'">
                  {{ item.position_quantity >= 0 ? '多' : '空' }}
                </span>
                <span v-if="item.order_count > 0" class="muted">{{ item.order_count }}笔</span>
              </span>
            </div>
          </el-option>
        </el-select>
      </div>

      <div class="kline-meta">
        <span v-if="klineData">
          {{ klineData.name || klineData.symbol }} · {{ klineData.bars.length }} 根 K 线 ·
          买卖点 {{ klineVisibleMarkerCount }}/{{ rawTradeMarkers.length }}
          <template v-if="klineData.source"> · {{ klineData.source }}</template>
        </span>
        <el-button
          v-if="klineData?.symbol"
          size="small"
          @click="emit('open-stock', klineData.symbol)"
        >
          <el-icon><TrendCharts /></el-icon>品种详情
        </el-button>
        <el-button
          size="small"
          :loading="klineLoading"
          @click="load(klineSymbol, klinePeriod)"
        >
          <el-icon><Refresh /></el-icon>刷新 K 线
        </el-button>
      </div>
    </div>

    <div v-if="selectedSymbolInfo || rawTradeMarkers.length" class="kline-summary-strip">
      <div v-if="selectedSymbolInfo && Math.abs(selectedSymbolInfo.position_quantity) > 1e-6">
        <span>当前持仓</span>
        <strong :class="selectedSymbolInfo.position_quantity >= 0 ? 'up' : 'down'">
          {{ selectedSymbolInfo.position_quantity >= 0 ? '多头' : '空头' }}
          {{ formatTradeQuantity(selectedSymbolInfo.position_quantity, klineTradeSummary.unit) }}
        </strong>
      </div>
      <div v-if="selectedSymbolInfo && selectedSymbolInfo.avg_price > 0">
        <span>持仓均价</span>
        <strong>{{ formatTradePrice(selectedSymbolInfo.avg_price) }}</strong>
      </div>
      <div v-if="selectedSymbolInfo && selectedSymbolInfo.last_price > 0">
        <span>最新参考价</span>
        <strong>{{ formatTradePrice(selectedSymbolInfo.last_price) }}</strong>
      </div>
      <div v-if="selectedSymbolInfo && Math.abs(selectedSymbolInfo.position_quantity) > 1e-6">
        <span>浮动损益</span>
        <strong :class="selectedSymbolInfo.unrealized_pnl >= 0 ? 'up' : 'down'">
          {{ n(selectedSymbolInfo.unrealized_pnl) }} 元
        </strong>
      </div>
      <div>
        <span>买入成交</span>
        <strong class="up">
          {{ klineTradeSummary.buyCount }} 笔
          <template v-if="klineTradeSummary.buyQty > 0">
            （{{ formatTradeQuantity(klineTradeSummary.buyQty, klineTradeSummary.unit) }}）
          </template>
        </strong>
      </div>
      <div>
        <span>卖出成交</span>
        <strong class="down">
          {{ klineTradeSummary.sellCount }} 笔
          <template v-if="klineTradeSummary.sellQty > 0">
            （{{ formatTradeQuantity(klineTradeSummary.sellQty, klineTradeSummary.unit) }}）
          </template>
        </strong>
      </div>
    </div>

    <el-alert
      v-if="klineError"
      type="warning"
      :closable="false"
      show-icon
      class="kline-alert"
      :title="klineError"
    >
      <el-button size="small" @click="load(klineSymbol, klinePeriod)">重试</el-button>
    </el-alert>

    <KLineChart
      ref="klineChartRef"
      :bars="klineData?.bars ?? []"
      :markers="klineMarkers"
      :name="klineData?.name || klineData?.symbol || account.symbol"
      height="520px"
      :loading="klineLoading"
      :period="klinePeriod"
      show-period-control
      :persist-key="`sim.${account.id}.${klineData?.symbol || account.symbol}`"
      @update:period="onPeriodChange"
    />

    <div class="marker-table-wrap">
      <div class="sub-head">
        <span>当前品种买卖点明细（点击行定位 K 线）</span>
        <span class="muted">共 {{ rawTradeMarkers.length }} 笔已成交</span>
      </div>
      <el-table
        :data="rawTradeMarkers"
        size="small"
        row-key="order_id"
        style="width: 100%"
        class="marker-table"
        @row-click="focusMarkerOnChart"
      >
        <el-table-column label="K 线时间" width="136">
          <template #default="{ row }">{{ barTime(row.time) || '--' }}</template>
        </el-table-column>
        <el-table-column label="信号时间" width="150">
          <template #default="{ row }">{{ dateTimeShort(row.signal_time) || '--' }}</template>
        </el-table-column>
        <el-table-column label="方向" width="72" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.side === 'buy' ? 'danger' : 'success'" effect="plain">
              {{ row.side === 'buy' ? '买入' : '卖出' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="成交价" width="110" align="right">
          <template #default="{ row }">
            <strong class="mono">{{ formatTradePrice(row.price) }}</strong>
          </template>
        </el-table-column>
        <el-table-column label="成交量" width="118" align="right">
          <template #default="{ row }">
            <strong class="mono">{{ formatTradeQuantity(row.quantity, row.unit) }}</strong>
          </template>
        </el-table-column>
        <el-table-column label="成交额" width="120" align="right">
          <template #default="{ row }">{{ n(row.notional) }}</template>
        </el-table-column>
        <el-table-column label="费用" width="84" align="right">
          <template #default="{ row }">{{ n(row.fee) }}</template>
        </el-table-column>
        <el-table-column label="已实现损益" width="110" align="right">
          <template #default="{ row }">
            <span :class="row.realized_pnl >= 0 ? 'up' : 'down'">{{ n(row.realized_pnl) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="说明" min-width="140" show-overflow-tooltip />
        <template #empty>
          <el-empty description="该品种暂无已成交买卖点" :image-size="48" />
        </template>
      </el-table>
    </div>
  </div>
</template>

<style scoped>
.kline-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 6px 0 10px;
}

.kline-symbols,
.kline-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.kline-meta {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.symbol-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  color: var(--qp-text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.symbol-chip:hover {
  border-color: var(--qp-accent-border);
}

.symbol-chip.active {
  border-color: var(--qp-accent);
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
}

.chip-name {
  color: var(--qp-muted);
  font-size: 11px;
}

.chip-badge {
  font-family: var(--qp-font-data);
  font-size: 11px;
  font-weight: 600;
}

.chip-orders {
  padding: 0 5px;
  border-radius: 999px;
  background: var(--qp-panel-3);
  color: var(--qp-muted-2);
  font-size: 10.5px;
}

.symbol-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
}

.symbol-option__meta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}

.kline-summary-strip {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
}

.kline-summary-strip > div {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.kline-summary-strip span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.kline-summary-strip strong {
  color: var(--qp-text);
  font-family: var(--qp-font-data);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.kline-alert {
  margin-bottom: 10px;
}

.marker-table-wrap {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--qp-border);
}

.sub-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  color: var(--qp-text-2);
  font-size: 13px;
  font-weight: 600;
}

.marker-table :deep(.el-table__row) {
  cursor: pointer;
}

.mono {
  font-family: var(--qp-font-mono);
}

.muted {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
