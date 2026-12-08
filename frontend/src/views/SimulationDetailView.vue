<script setup lang="ts">
/** Single simulation strategy: runtime state, persisted signals, orders and positions. */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { runtimeApi } from '@/api'
import DataFreshness from '@/components/DataFreshness.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import MetricCard from '@/components/MetricCard.vue'
import PublishSimulationDrawer from '@/components/PublishSimulationDrawer.vue'
import SimulationKlineTab from '@/components/simulation/SimulationKlineTab.vue'
import {
  SIMULATION_OPERATIONAL_REFRESH_MS,
  SIMULATION_PNL_REFRESH_MS,
} from '@/config/simulation'
import { compact, dateTime, dateTimeShort, fmt } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { registerRefresh } from '@/utils/refreshScheduler'
import { describeSignalPush, signalPushFeedback } from '@/utils/signalPush'
import type {
  EquityPoint,
  SimulationAccount,
  SimulationLog,
  SimulationOrder,
  SimulationPnlAnalysis,
  SimulationPosition,
  SimulationSignal,
} from '@/types'

const props = defineProps<{ id: number }>()
const route = useRoute()
const router = useRouter()

type DetailTab = 'status' | 'kline' | 'signals' | 'positions' | 'orders' | 'pnl' | 'logs'

const account = ref<SimulationAccount | null>(null)
const positions = ref<SimulationPosition[]>([])
const orders = ref<SimulationOrder[]>([])
const allSignals = ref<SimulationSignal[]>([])
const pnl = ref<SimulationPnlAnalysis | null>(null)
const logs = ref<SimulationLog[]>([])
const activeTab = ref<DetailTab>('status')
const changedOnly = ref(false)
const pnlInterval = ref<'daily' | 'hourly'>('daily')
const loading = ref(false)
const loadingSignals = ref(false)
const acting = ref(false)
const togglingSignalPush = ref(false)
const pushing = ref<'' | 'morning' | 'close' | 'night'>('')
const pushEvaluate = ref(false)
const lastLoadedAt = ref<number | null>(null)

const klineSymbol = ref('')
const klineTabRef = ref<{
  refresh: (symbolOverride?: string) => Promise<void>
  hasLoaded: () => boolean
} | null>(null)

const signalPushEnabled = computed(() => account.value?.execution.signal_push_enabled !== false)

async function toggleSignalPush(enabled: boolean): Promise<void> {
  if (!account.value || togglingSignalPush.value || account.value.status === 'superseded') return
  togglingSignalPush.value = true
  try {
    account.value = await runtimeApi.updateSignalPush(props.id, { enabled })
    ElMessage.success(`信号发送已${enabled ? '开启' : '关闭'}`)
    await loadDetail()
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '切换信号发送开关失败')
  } finally {
    togglingSignalPush.value = false
  }
}
const reconfigureVisible = ref(false)
const loadError = ref('')
let stopRefresh: (() => void) | null = null
let stopPnlRefresh: (() => void) | null = null
let releasePageRefresh: (() => void) | null = null

const statusText: Record<string, string> = {
  running: '运行中',
  stopped: '已停止',
  error: '异常',
  superseded: '历史版本',
}

const statusTone: Record<string, 'success' | 'info' | 'warning' | 'danger'> = {
  running: 'success',
  stopped: 'info',
  error: 'danger',
  superseded: 'info',
}

const tabOrder: DetailTab[] = ['status', 'kline', 'signals', 'positions', 'orders', 'pnl', 'logs']

const pnlCurve = computed<EquityPoint[]>(() => {
  const points = pnl.value?.points ?? []
  let peak = 0
  return points.map((point) => {
    peak = Math.max(peak, point.equity)
    return {
      time: point.time,
      equity: point.equity,
      benchmark: 1,
      drawdown: peak > 0 ? point.equity / peak - 1 : 0,
      position: point.exposure,
    }
  })
})

const orderStats = computed(() => {
  const filled = orders.value.filter((item) => item.status === 'filled')
  return {
    filled: filled.length,
    rejected: orders.value.filter((item) => item.status === 'rejected').length,
    sell: filled.filter((item) => item.side === 'sell').length,
    fees: filled.reduce((sum, item) => sum + item.fee, 0),
  }
})

const currentTargets = computed(() =>
  Object.entries(account.value?.last_targets ?? {})
    .filter(([, value]) => Math.abs(value) > 1e-6)
    .sort((left, right) => Math.abs(right[1]) - Math.abs(left[1])),
)

const signals = computed(() =>
  changedOnly.value ? allSignals.value.filter((item) => item.changed) : allSignals.value,
)
const changedSignalCount = computed(() => allSignals.value.filter((item) => item.changed).length)
const latestPushSignal = computed(() =>
  allSignals.value.find((item) =>
    item.slot === 'morning' || item.slot === 'close' || item.slot === 'night',
  ),
)

const signalScheduleText = computed(() => {
  if (!account.value) return '--'
  const morning = account.value.execution.signal_push_morning || '08:55'
  const forced = [
    account.value.execution.signal_push_close_always ? '收盘必发' : '',
    account.value.execution.signal_push_night_always ? '夜盘必发' : '',
  ].filter(Boolean)
  const forcedText = forced.length ? ` · ${forced.join(' / ')}` : ''
  if (account.value.market !== 'futures') {
    return `${morning} / ${account.value.execution.signal_push_close || '15:05'}${forcedText}`
  }
  const close = account.value.execution.signal_push_close || '自动'
  const night = account.value.execution.signal_push_night || '按品种自动'
  return `${morning} / 日盘 ${close} / 夜盘 ${night}${forcedText}`
})

function pct(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function n(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) return '--'
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function holdingText(openedAt: string | null | undefined): string {
  if (!openedAt) return '--'
  const start = new Date(String(openedAt).replace(' ', 'T')).getTime()
  if (!Number.isFinite(start)) return '--'
  const diff = Date.now() - start
  if (diff < 0) return '--'
  const minutes = Math.floor(diff / 60_000)
  if (minutes < 60) return `${Math.max(1, minutes)} 分钟`
  const hours = Math.floor(diff / 3_600_000)
  if (hours < 24) return `${hours} 小时`
  const days = Math.floor(diff / 86_400_000)
  if (days < 30) return `${days} 天`
  return `${Math.floor(days / 30)} 个月`
}

function targetLabel(value: number): string {
  const percent = `${(Math.abs(value) * 100).toFixed(2)}%`
  if (value > 0) return `多头 ${percent}`
  if (value < 0) return `空头 ${percent}`
  return '空仓'
}

function signalSummary(signal: SimulationSignal): string {
  const label = (symbol: string) => {
    const detail = signal.details?.[symbol]
    const name = detail?.name && detail.name !== symbol ? detail.name : ''
    return name ? `${symbol} ${name}` : symbol
  }
  const detailRows = Object.values(signal.details ?? {}).filter(
    (row) => row && row.symbol && (row.action === 'close' || row.action === 'reduce'),
  )
  const closing = signal.action === 'close' || signal.action === 'reduce' || signal.action === 'flat'
  if (closing && detailRows.length) {
    const names = detailRows
      .map((row) => (row.name && row.name !== row.symbol ? `${row.symbol} ${row.name}` : row.symbol))
      .join(', ')
    return `${signalAction(signal)} · ${names}`
  }
  if (signal.slot === 'morning' || signal.slot === 'close' || signal.slot === 'night') {
    const symbols = Object.keys(signal.targets).map(label).join(', ')
    return symbols ? `${signalAction(signal)} · ${symbols}` : '无符合条件的标的'
  }
  const rows = Object.entries(signal.targets)
    .filter(([, value]) => Math.abs(value) > 1e-6)
    .sort((left, right) => Math.abs(right[1]) - Math.abs(left[1]))
    .map(([symbol, value]) => `${label(symbol)} ${(value * 100).toFixed(2)}%`)
  return rows.length ? rows.join(' · ') : '空仓'
}

function signalTargets(signal: SimulationSignal) {
  return Object.entries(signal.targets)
    .sort((left, right) => Math.abs(right[1]) - Math.abs(left[1]))
    .map(([symbol, target]) => {
      const detail = signal.details?.[symbol]
      return {
        symbol,
        target,
        price: signal.prices[symbol] ?? null,
        name: detail?.name ?? '',
        quantity: detail?.quantity ?? null,
        avgPrice: detail?.avg_price ?? null,
        pnl: detail?.pnl ?? null,
        pnlPct: detail?.pnl_pct ?? null,
        holdingText: detail?.holding_text ?? '',
        source: detail?.source ?? '',
      }
    })
}

function signalDetailSummary(signal: SimulationSignal): {
  count: number
  pnl: number
  pnlPct: number | null
  holdingText: string
} | null {
  const rows = Object.values(signal.details ?? {}).filter(
    (row) =>
      row &&
      (row.action === 'close' || row.action === 'reduce' || row.action === 'hold') &&
      row.pnl !== null &&
      row.pnl !== undefined,
  )
  if (!rows.length) return null
  const pnl = rows.reduce((sum, row) => sum + Number(row.pnl ?? 0), 0)
  const cost = rows.reduce((sum, row) => {
    const qty = Math.abs(Number(row.quantity ?? 0))
    const avg = Number(row.avg_price ?? 0)
    return sum + qty * avg * Number(row.multiplier ?? 1)
  }, 0)
  const days = rows
    .map((row) => row.holding_days)
    .filter((value): value is number => value !== null && value !== undefined)
  return {
    count: rows.length,
    pnl,
    pnlPct: cost > 0 ? pnl / cost : null,
    holdingText: days.length ? `${(days.reduce((sum, value) => sum + value, 0) / days.length).toFixed(1)} 天` : '',
  }
}

const actionTone: Record<string, 'success' | 'danger' | 'warning' | 'info'> = {
  open_long: 'danger',
  open_short: 'success',
  close: 'warning',
  hold: 'info',
  flat: 'info',
  mixed: 'info',
}

const actionText: Record<string, string> = {
  open_long: '开多',
  open_short: '开空',
  close: '平仓',
  hold: '持有不动',
  flat: '空仓',
  mixed: '多标的',
}

function signalAction(signal: SimulationSignal): string {
  return signal.action_cn || actionText[signal.action ?? ''] || '--'
}

function signalSlot(signal: SimulationSignal): string {
  if (signal.slot === 'morning') return '早盘'
  if (signal.slot === 'close') return '收盘'
  if (signal.slot === 'night') return '夜盘'
  return '日线'
}

function pushSlotLabel(slot: 'morning' | 'close' | 'night'): string {
  if (slot === 'morning') return '早盘'
  if (slot === 'night') return '夜盘'
  return '收盘'
}

async function pushSignal(slot: 'morning' | 'close' | 'night'): Promise<void> {
  if (!account.value || pushing.value) return
  const mode = pushEvaluate.value ? 'reevaluate' : 'resend'
  const plan = describeSignalPush(pushSlotLabel(slot), mode)
  try {
    await ElMessageBox.confirm(plan.message, plan.title, {
      confirmButtonText: plan.confirmText,
      cancelButtonText: '取消',
      type: mode === 'reevaluate' ? 'warning' : 'info',
    })
  } catch {
    return
  }
  pushing.value = slot
  try {
    const result = await runtimeApi.pushSignal(props.id, slot, pushEvaluate.value)
    const action = result.action_cn || actionText[result.action] || '已生成'
    const feedback = signalPushFeedback(result)
    const message = `${pushSlotLabel(slot)}信号：${action}，${feedback.message}`
    if (feedback.type === 'success') ElMessage.success(message)
    else if (feedback.type === 'warning') ElMessage.warning(message)
    else ElMessage.error(message)
    await Promise.all([loadDetail(), loadPnl()])
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '信号推送失败')
  } finally {
    pushing.value = ''
  }
}

function tabFromRoute(): DetailTab {
  if (route.name === 'simulation-signals' || route.query.tab === 'signals') return 'signals'
  const queryTab = String(route.query.tab ?? '') as DetailTab
  return tabOrder.includes(queryTab) ? queryTab : 'status'
}

function detailPath(): string {
  return `/runtime/simulations/${props.id}`
}

function signalPath(): string {
  return `/runtime/simulations/${props.id}/signals`
}

async function loadSignals() {
  loadingSignals.value = true
  try {
    allSignals.value = await runtimeApi.signals(props.id, { limit: 500 })
  } finally {
    loadingSignals.value = false
  }
}

async function loadDetail(): Promise<void> {
  const [nextPositions, nextOrders, nextSignals, nextLogs] = await Promise.all([
    runtimeApi.positions(props.id),
    runtimeApi.orders(props.id, { limit: 500 }),
    runtimeApi.signals(props.id, { limit: 500 }),
    runtimeApi.logs(props.id, 300),
  ])
  positions.value = nextPositions
  orders.value = nextOrders
  allSignals.value = nextSignals
  logs.value = nextLogs
}

async function loadPnl(): Promise<void> {
  pnl.value = await runtimeApi.pnl(props.id, pnlInterval.value)
}

async function inspectSymbolKline(symbol: string): Promise<void> {
  const code = String(symbol || '').trim()
  if (!code) return
  klineSymbol.value = code
  if (activeTab.value !== 'kline') {
    await changeTab('kline')
  }
  await klineTabRef.value?.refresh(code)
}

function openStockDetail(symbol: string): void {
  if (!account.value || !symbol) return
  void router.push({
    path: `/detail/stock/${encodeURIComponent(symbol)}`,
    query: { market: account.value.market },
  })
}

watch(pnlInterval, () => {
  void loadPnl()
})

async function refreshOperational(showLoading = false): Promise<void> {
  if (showLoading) loading.value = true
  loadError.value = ''
  try {
    account.value = await runtimeApi.simulation(props.id)
    await loadDetail()
    lastLoadedAt.value = Date.now()
    if (activeTab.value === 'kline') {
      void klineTabRef.value?.refresh()
    }
  } catch (error) {
    loadError.value = (error as { message?: string }).message ?? '仿真策略读取失败'
  } finally {
    if (showLoading) loading.value = false
  }
}

async function refreshAll(showLoading = true): Promise<void> {
  if (showLoading) loading.value = true
  loadError.value = ''
  try {
    account.value = await runtimeApi.simulation(props.id)
    const tasks: Array<Promise<unknown>> = [loadDetail(), loadPnl()]
    if (activeTab.value === 'kline' || klineTabRef.value?.hasLoaded()) {
      tasks.push(klineTabRef.value?.refresh() ?? Promise.resolve())
    }
    await Promise.all(tasks)
    lastLoadedAt.value = Date.now()
  } catch (error) {
    loadError.value = (error as { message?: string }).message ?? '仿真策略读取失败'
  } finally {
    if (showLoading) loading.value = false
  }
}

function restartRefresh(): void {
  stopRefresh?.()
  stopPnlRefresh?.()
  stopRefresh = registerRefresh(`runtime:simulation:${props.id}`, () => refreshOperational(), {
    intervalMs: SIMULATION_OPERATIONAL_REFRESH_MS,
  })
  stopPnlRefresh = registerRefresh(`runtime:simulation:pnl:${props.id}`, loadPnl, {
    intervalMs: SIMULATION_PNL_REFRESH_MS,
  })
}

async function changeTab(name: string | number): Promise<void> {
  const next = String(name) as DetailTab
  if (!tabOrder.includes(next)) return
  activeTab.value = next
  const nextPath = next === 'signals'
    ? signalPath()
    : `${detailPath()}${next === 'status' ? '' : `?tab=${next}`}`
  if (next === 'pnl') await loadPnl()
  if (`${route.path}${route.query.tab ? `?tab=${String(route.query.tab)}` : ''}` !== nextPath) {
    await router.replace(nextPath)
  }
}

async function action(name: 'start' | 'stop' | 'runOnce'): Promise<void> {
  if (!account.value || acting.value) return
  acting.value = true
  try {
    account.value =
      name === 'start'
        ? await runtimeApi.start(props.id)
        : name === 'stop'
          ? await runtimeApi.stop(props.id)
          : await runtimeApi.runOnce(props.id)
    const tasks: Array<Promise<unknown>> = [loadDetail(), loadPnl()]
    if (activeTab.value === 'kline' || klineTabRef.value?.hasLoaded()) {
      tasks.push(klineTabRef.value?.refresh() ?? Promise.resolve())
    }
    await Promise.all(tasks)
    ElMessage.success(
      name === 'start' ? '仿真已启动' : name === 'stop' ? '仿真已停止' : '已执行一轮仿真',
    )
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '操作失败')
    await refreshAll(false)
  } finally {
    acting.value = false
  }
}

function openBacktest(): void {
  if (account.value?.backtest_run_id) {
    void router.push({ name: 'backtest-report', params: { id: account.value.backtest_run_id } })
  } else {
    void router.push('/backtests')
  }
}

async function onReconfigured(next: SimulationAccount): Promise<void> {
  reconfigureVisible.value = false
  await router.replace(`/runtime/simulations/${next.id}`)
}

watch(
  () => route.fullPath,
  () => {
    activeTab.value = tabFromRoute()
  },
)
watch(
  () => props.id,
  async () => {
    klineSymbol.value = ''
    activeTab.value = tabFromRoute()
    await refreshAll()
    restartRefresh()
  },
)

onMounted(async () => {
  activeTab.value = tabFromRoute()
  await refreshAll()
  releasePageRefresh = registerPageRefresh(() => refreshAll(false))
  restartRefresh()
})

onUnmounted(() => {
  releasePageRefresh?.()
  stopRefresh?.()
  stopPnlRefresh?.()
})
</script>

<template>
  <div class="simulation-detail-page" v-loading="loading">
    <section class="runtime-hero">
      <div class="hero-copy">
        <el-button link class="back-link" @click="router.push('/runtime')">
          <el-icon><ArrowLeft /></el-icon>返回仿真策略列表
        </el-button>
        <div class="eyebrow">SIMULATION STRATEGY</div>
        <h1>{{ account?.name || `仿真策略 #${id}` }}</h1>
        <div v-if="account" class="hero-meta">
          <el-tag :type="statusTone[account.status]" effect="plain">
            {{ statusText[account.status] ?? account.status }}
          </el-tag>
          <span>账户 #{{ account.id }}</span>
          <span>代码 v{{ account.strategy_version_no }}</span>
          <span>{{ account.market }}/{{ account.symbol }} · {{ account.period }}</span>
          <span>回测 #{{ account.backtest_run_id ?? '--' }}</span>
          <DataFreshness :updated-at="lastLoadedAt" :loading="loading" :stale="Boolean(loadError)" />
        </div>
      </div>

      <div v-if="account" class="hero-actions">
        <label class="signal-switch-pill" :class="{ disabled: !signalPushEnabled }">
          <span>发送信号</span>
          <el-switch
            :model-value="signalPushEnabled"
            size="small"
            :loading="togglingSignalPush"
            :disabled="account.status === 'superseded'"
            @change="(val: string | number | boolean) => toggleSignalPush(Boolean(val))"
          />
        </label>
        <el-button @click="openBacktest">
          <el-icon><Tickets /></el-icon>回测 / 重新发布
        </el-button>
        <el-button @click="reconfigureVisible = true">
          <el-icon><SetUp /></el-icon>调整本金 / 参数
        </el-button>
        <el-button
          v-if="account.status !== 'running'"
          type="success"
          :loading="acting"
          @click="action('start')"
        >
          启动
        </el-button>
        <el-button v-else type="warning" plain :loading="acting" @click="action('stop')">
          停止
        </el-button>
        <el-button type="primary" plain :loading="acting" @click="action('runOnce')">
          <el-icon><CaretRight /></el-icon>立即运行
        </el-button>
        <el-button circle :loading="loading" title="刷新" @click="refreshAll()">
          <el-icon><Refresh /></el-icon>
        </el-button>
      </div>
    </section>

    <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" />

    <template v-if="account">
      <div class="detail-metrics">
        <MetricCard label="名义本金" :value="compact(account.notional_capital)" unit="元" />
        <MetricCard label="账户权益" :value="compact(account.equity)" unit="元" tone="accent" />
        <MetricCard
          label="总损益"
          :value="n(account.total_pnl)"
          unit="元"
          :tone="account.total_pnl >= 0 ? 'up' : 'down'"
        />
        <MetricCard label="收益率" :value="pct(account.total_return)" :tone="account.total_return >= 0 ? 'up' : 'down'" />
        <MetricCard
          label="浮动损益"
          :value="n(account.unrealized_pnl)"
          unit="元"
          :tone="account.unrealized_pnl >= 0 ? 'up' : 'down'"
        />
        <MetricCard label="头寸 / 订单 / 信号" :value="`${account.position_count} / ${account.order_count} / ${account.signal_count}`" />
      </div>

      <section class="terminal-panel detail-body">
        <el-tabs v-model="activeTab" @tab-change="changeTab">
          <el-tab-pane label="运行状态" name="status">
            <div class="status-layout">
              <section class="state-card">
                <div class="sub-head">
                  <span>账户状态</span>
                  <el-tag :type="statusTone[account.status]" effect="plain">
                    {{ statusText[account.status] }}
                  </el-tag>
                </div>
                <el-descriptions :column="1" size="small" border>
                  <el-descriptions-item label="自动恢复">
                    {{ account.auto_start ? '开启' : '关闭' }}
                  </el-descriptions-item>
                  <el-descriptions-item label="最近运行">{{ dateTime(account.last_run_at) || '--' }}</el-descriptions-item>
                  <el-descriptions-item label="下次运行">{{ dateTime(account.next_run_at) || '--' }}</el-descriptions-item>
                  <el-descriptions-item label="最近信号">{{ dateTime(account.last_signal_time) || '等待首次求值' }}</el-descriptions-item>
                  <el-descriptions-item label="市场时间">{{ dateTime(account.last_market_time) || '--' }}</el-descriptions-item>
                  <el-descriptions-item label="发布时间">{{ dateTime(account.published_at) || '--' }}</el-descriptions-item>
                  <el-descriptions-item label="最近更新">{{ dateTime(account.updated_at) || '--' }}</el-descriptions-item>
                </el-descriptions>
                <el-alert
                  v-if="account.last_error"
                  class="run-error"
                  type="error"
                  :closable="false"
                  show-icon
                  :title="account.last_error"
                />
              </section>

              <section class="state-card">
                <div class="sub-head">
                  <span>当前目标仓位</span>
                  <span class="muted">最近一次策略输出</span>
                </div>
                <div v-if="currentTargets.length" class="target-list">
                  <div v-for="[symbol, target] in currentTargets" :key="symbol" class="target-row">
                    <div>
                      <button type="button" class="symbol-link" @click="inspectSymbolKline(symbol)">
                        <strong>{{ symbol }}</strong>
                        <span class="symbol-link__hint">K线</span>
                      </button>
                      <span :class="target >= 0 ? 'up' : 'down'">{{ targetLabel(target) }}</span>
                    </div>
                    <el-progress
                      :percentage="Math.min(100, Math.abs(target) * 100)"
                      :show-text="false"
                      :color="target >= 0 ? 'var(--qp-up)' : 'var(--qp-down)'"
                    />
                  </div>
                </div>
                <el-empty v-else description="当前目标为空仓" :image-size="54" />

                <el-alert
                  v-if="latestPushSignal"
                  class="run-error"
                  type="success"
                  :closable="false"
                  show-icon
                  :title="`最新${signalSlot(latestPushSignal)}信号：${signalAction(latestPushSignal)} · ${signalSummary(latestPushSignal)}`"
                  :description="`信号时间 ${dateTimeShort(latestPushSignal.signal_time)}；早盘、日盘收盘及适用的夜盘时段会自动生成，未配置渠道时也会落本地存档与运行日志。`"
                />

                <div class="execution-grid">
                  <div>
                    <span>行情拉取间隔</span>
                    <strong>
                      {{ account.execution.poll_interval_seconds
                        ? `${Math.round(account.execution.poll_interval_seconds / 60)} 分钟`
                        : '--' }}
                    </strong>
                  </div>
                  <div><span>历史窗口</span><strong>{{ account.execution.history_bars ?? '--' }} 根</strong></div>
                  <div><span>仓位比例</span><strong>{{ pct(account.execution.position_pct) }}</strong></div>
                  <div><span>允许做空</span><strong>{{ account.execution.allow_short ? '是' : '否' }}</strong></div>
                  <div>
                    <span>时段信号</span>
                    <strong>{{ account.execution.signal_push_enabled === false ? '关闭' : '开启' }}</strong>
                  </div>
                  <div>
                    <span>信号时段</span>
                    <strong>{{ signalScheduleText }}</strong>
                  </div>
                </div>
              </section>
            </div>
          </el-tab-pane>

          <el-tab-pane label="K 线与买卖点" name="kline" lazy>
            <SimulationKlineTab
              ref="klineTabRef"
              :account="account"
              :active="activeTab === 'kline'"
              :initial-symbol="klineSymbol"
              @open-stock="openStockDetail"
            />
          </el-tab-pane>

          <el-tab-pane :label="`信号 ${account.signal_count}`" name="signals">
            <div class="tab-toolbar">
              <span>
                已保存 {{ allSignals.length }} 条 · 目标变化 {{ changedSignalCount }} 条 ·
                当前显示 {{ signals.length }} 条 · 同一信号时间自动去重
              </span>
              <div class="signal-actions">
                <el-switch
                  :model-value="signalPushEnabled"
                  :loading="togglingSignalPush"
                  :disabled="account.status === 'superseded'"
                  active-text="发送信号"
                  @change="(val: string | number | boolean) => toggleSignalPush(Boolean(val))"
                />
                <el-switch v-model="changedOnly" active-text="仅看目标变化" />
                <el-switch
                  v-model="pushEvaluate"
                  active-text="发送前重跑策略"
                  title="开启后会先重新运行策略，可能产生订单，再发送信号"
                />
                <el-button
                  size="small"
                  :loading="pushing === 'morning'"
                  :disabled="!signalPushEnabled"
                  :title="signalPushEnabled ? '补发早盘信号' : '请先开启发送信号开关'"
                  @click="pushSignal('morning')"
                >
                  早盘信号
                </el-button>
                <el-button
                  size="small"
                  :loading="pushing === 'close'"
                  :disabled="!signalPushEnabled"
                  :title="signalPushEnabled ? '补发收盘信号' : '请先开启发送信号开关'"
                  @click="pushSignal('close')"
                >
                  收盘信号
                </el-button>
                <el-button
                  v-if="account.market === 'futures'"
                  size="small"
                  :loading="pushing === 'night'"
                  :disabled="!signalPushEnabled"
                  :title="signalPushEnabled ? '补发夜盘信号' : '请先开启发送信号开关'"
                  @click="pushSignal('night')"
                >
                  夜盘信号
                </el-button>
                <el-button size="small" :loading="loadingSignals" @click="loadSignals">
                  <el-icon><Refresh /></el-icon>刷新信号
                </el-button>
              </div>
            </div>
            <el-table
              v-loading="loadingSignals"
              :data="signals"
              row-key="id"
              size="small"
              style="width: 100%"
            >
              <el-table-column type="expand">
                <template #default="{ row }">
                  <div class="signal-expand">
                    <div v-for="item in signalTargets(row)" :key="item.symbol" class="signal-target">
                      <div class="signal-target__head">
                        <strong>{{ item.name || item.symbol }}</strong>
                        <span class="mono">{{ item.symbol }}</span>
                        <span class="signal-target__tag">{{ targetLabel(item.target) }}</span>
                      </div>
                      <div class="signal-target__line">
                        <span v-if="item.quantity !== null" class="mono">
                          持仓 {{ n(Math.abs(item.quantity), 0) }}
                        </span>
                        <span v-if="item.avgPrice" class="mono">成本 {{ fmt(item.avgPrice, 3) }}</span>
                        <span class="mono">参考价 {{ item.price == null ? '--' : fmt(item.price, 4) }}</span>
                      </div>
                      <div v-if="item.pnl !== null || item.holdingText" class="signal-target__line">
                        <span v-if="item.pnl !== null" :class="item.pnl >= 0 ? 'up' : 'down'">
                          盈亏 {{ n(item.pnl) }}（{{ pct(item.pnlPct) }}）
                        </span>
                        <span v-if="item.holdingText">持有 {{ item.holdingText }}</span>
                        <span v-if="item.source === 'estimate'" class="muted">按参考价估算</span>
                        <span v-else-if="item.source === 'orders'" class="muted">按成交记录</span>
                      </div>
                    </div>
                    <el-empty v-if="!signalTargets(row).length" description="该信号目标为空仓" :image-size="44" />
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="信号时间" width="156">
                <template #default="{ row }">{{ dateTimeShort(row.signal_time) }}</template>
              </el-table-column>
              <el-table-column label="时段" width="76" align="center">
                <template #default="{ row }">
                  <el-tag size="small" effect="plain" :type="row.slot === 'bar' ? 'info' : 'success'">
                    {{ signalSlot(row) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="动作" width="100" align="center">
                <template #default="{ row }">
                  <el-tag
                    v-if="row.action"
                    size="small"
                    effect="plain"
                    :type="actionTone[row.action] ?? 'info'"
                  >
                    {{ signalAction(row) }}
                  </el-tag>
                  <span v-else>--</span>
                </template>
              </el-table-column>
              <el-table-column label="类型" width="104" align="center">
                <template #default="{ row }">
                  <el-tag :type="row.changed ? 'warning' : 'info'" effect="plain">
                    {{ row.changed ? '目标变化' : '目标维持' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="目标仓位" min-width="280" show-overflow-tooltip>
                <template #default="{ row }">{{ signalSummary(row) }}</template>
              </el-table-column>
              <el-table-column label="持仓/平仓盈亏" min-width="230" show-overflow-tooltip>
                <template #default="{ row }">
                  <template v-if="signalDetailSummary(row)">
                    <span :class="(signalDetailSummary(row)?.pnl ?? 0) >= 0 ? 'up' : 'down'">
                      {{ n(signalDetailSummary(row)?.pnl) }}
                    </span>
                    <span v-if="signalDetailSummary(row)?.pnlPct !== null" class="muted">
                      （{{ pct(signalDetailSummary(row)?.pnlPct) }}）
                    </span>
                    <span class="muted">
                      · {{ signalDetailSummary(row)?.count }} 只 · 持有
                      {{ signalDetailSummary(row)?.holdingText || '—' }}
                    </span>
                  </template>
                  <span v-else class="muted">--</span>
                </template>
              </el-table-column>
              <el-table-column prop="source" label="数据源" min-width="180" show-overflow-tooltip />
              <el-table-column label="订单" width="76" align="right">
                <template #default="{ row }">{{ row.order_count }}</template>
              </el-table-column>
              <el-table-column label="落库时间" width="156">
                <template #default="{ row }">{{ dateTimeShort(row.created_at) }}</template>
              </el-table-column>
              <template #empty>
                <el-empty description="暂无已落库信号，点击「立即运行」生成信号" :image-size="60" />
              </template>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="`头寸 ${positions.length}`" name="positions">
            <el-table :data="positions" size="small" style="width: 100%">
              <el-table-column label="标的" min-width="140">
                <template #default="{ row }">
                  <button type="button" class="symbol-link" @click="inspectSymbolKline(row.symbol)">
                    <strong>{{ row.symbol }}</strong>
                    <span class="symbol-link__hint">K线</span>
                  </button>
                  <div class="muted">{{ row.name }}</div>
                </template>
              </el-table-column>
              <el-table-column label="方向" width="70" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.quantity >= 0 ? 'danger' : 'success'" effect="plain">
                    {{ row.quantity >= 0 ? '多' : '空' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="数量 / 可卖" width="130" align="right">
                <template #default="{ row }">{{ n(Math.abs(row.quantity), 0) }} / {{ n(Math.abs(row.available_quantity), 0) }}</template>
              </el-table-column>
              <el-table-column label="均价" width="100" align="right">
                <template #default="{ row }">{{ fmt(row.avg_price, 3) }}</template>
              </el-table-column>
              <el-table-column label="最新价" width="100" align="right">
                <template #default="{ row }">{{ fmt(row.last_price, 3) }}</template>
              </el-table-column>
              <el-table-column label="持有时间" width="110" align="right">
                <template #default="{ row }">
                  <el-tooltip
                    v-if="row.opened_at"
                    :content="`建仓时间 ${dateTime(row.opened_at)}`"
                    placement="top"
                  >
                    <span>{{ holdingText(row.opened_at) }}</span>
                  </el-tooltip>
                  <span v-else class="muted">--</span>
                </template>
              </el-table-column>
              <el-table-column label="市值" width="120" align="right">
                <template #default="{ row }">{{ n(row.market_value) }}</template>
              </el-table-column>
              <el-table-column label="浮动损益" width="120" align="right">
                <template #default="{ row }">
                  <span :class="row.unrealized_pnl >= 0 ? 'up' : 'down'">{{ n(row.unrealized_pnl) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="收益率" width="100" align="right">
                <template #default="{ row }">{{ pct(row.return_pct) }}</template>
              </el-table-column>
              <template #empty><el-empty description="当前空仓" :image-size="54" /></template>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="`订单 ${orders.length}`" name="orders">
            <div class="tab-toolbar">
              <span>成交 {{ orderStats.filled }} 笔 · 拒绝 {{ orderStats.rejected }} 笔 · 卖出 {{ orderStats.sell }} 笔</span>
              <span>累计成交费用 {{ n(orderStats.fees) }} 元</span>
            </div>
            <el-table :data="orders" size="small" style="width: 100%">
              <el-table-column prop="order_ref" label="订单号" min-width="155">
                <template #default="{ row }"><span class="mono">{{ row.order_ref }}</span></template>
              </el-table-column>
              <el-table-column label="信号时间" min-width="136">
                <template #default="{ row }">{{ dateTimeShort(row.signal_time) }}</template>
              </el-table-column>
              <el-table-column prop="symbol" label="标的" min-width="104">
                <template #default="{ row }">
                  <button type="button" class="symbol-link" @click="inspectSymbolKline(row.symbol)">
                    <strong>{{ row.symbol }}</strong>
                    <span class="symbol-link__hint">K线</span>
                  </button>
                </template>
              </el-table-column>
              <el-table-column label="方向" width="66" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.side === 'buy' ? 'danger' : 'success'" effect="plain">
                    {{ row.side === 'buy' ? '买入' : '卖出' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="76" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.status === 'filled' ? 'success' : row.status === 'rejected' ? 'danger' : 'info'">
                    {{ row.status }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="数量" min-width="84" align="right">
                <template #default="{ row }">{{ n(row.quantity, 0) }}</template>
              </el-table-column>
              <el-table-column label="成交价" min-width="92" align="right">
                <template #default="{ row }">{{ fmt(row.fill_price, 3) }}</template>
              </el-table-column>
              <el-table-column label="成交额" min-width="104" align="right">
                <template #default="{ row }">{{ n(row.notional) }}</template>
              </el-table-column>
              <el-table-column label="费用" min-width="80" align="right">
                <template #default="{ row }">{{ n(row.fee) }}</template>
              </el-table-column>
              <el-table-column label="已实现" min-width="96" align="right">
                <template #default="{ row }">
                  <span :class="row.realized_pnl >= 0 ? 'up' : 'down'">{{ n(row.realized_pnl) }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="reason" label="说明" min-width="140" show-overflow-tooltip />
              <template #empty><el-empty description="尚未生成订单" :image-size="54" /></template>
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="持仓损益" name="pnl">
            <div class="pnl-meta">
              <el-radio-group v-model="pnlInterval" size="small">
                <el-radio-button value="daily">日线</el-radio-button>
                <el-radio-button value="hourly">小时线</el-radio-button>
              </el-radio-group>
              <span>只统计交易市场的工作日，周末与休市日不计入</span>
              <span>最近快照 {{ dateTime(pnl?.end) || '等待首次生成' }}</span>
            </div>
            <div class="pnl-summary">
              <MetricCard label="总收益率" :value="pct(pnl?.total_return)" :tone="(pnl?.total_return ?? 0) >= 0 ? 'up' : 'down'" />
              <MetricCard label="最大回撤" :value="pct(pnl?.max_drawdown)" tone="down" />
              <MetricCard label="当前敞口" :value="pct(pnl?.current_exposure)" />
              <MetricCard label="总敞口 / 净敞口" :value="`${compact(pnl?.gross_exposure)} / ${compact(pnl?.net_exposure)}`" />
              <MetricCard label="盈利 / 亏损头寸" :value="`${pnl?.winning_positions ?? 0} / ${pnl?.losing_positions ?? 0}`" />
            </div>
            <EquityCurveChart :equity="pnlCurve" height="420px" :show-benchmark="false" />
          </el-tab-pane>

          <el-tab-pane label="运行日志" name="logs">
            <div class="runtime-logs">
              <div v-for="line in logs" :key="line.id" class="log-line" :class="line.level">
                <span>{{ dateTime(line.created_at) }}</span>
                <p>{{ line.message }}</p>
              </div>
              <el-empty v-if="!logs.length" description="暂无运行日志" :image-size="54" />
            </div>
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>

    <section v-else-if="!loading" class="terminal-panel empty-detail">
      <el-empty
        :description="loadError ? '仿真详情未加载，请检查服务后重试' : '没有找到这条仿真策略'"
        :image-size="80"
      >
        <el-button v-if="loadError" type="primary" @click="refreshAll()">重新加载</el-button>
        <el-button v-else type="primary" @click="router.push('/runtime')">返回策略列表</el-button>
      </el-empty>
    </section>

    <PublishSimulationDrawer
      v-model="reconfigureVisible"
      :run="null"
      :account="account"
      @published="onReconfigured"
    />
  </div>
</template>

<style scoped>
.simulation-detail-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.runtime-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--qp-border);
}

.hero-copy {
  min-width: 0;
}

.back-link {
  margin: 0 0 10px;
  color: var(--qp-muted);
}

.eyebrow {
  color: var(--qp-accent);
  font-family: var(--qp-font-data);
  font-size: var(--qp-font-caption);
  font-weight: 700;
  letter-spacing: 0.13em;
}

h1 {
  margin: 4px 0 0;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 26px;
  font-weight: 700;
}

.hero-meta {
  display: flex;
  align-items: center;
  gap: 8px 12px;
  flex-wrap: wrap;
  margin-top: 8px;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.hero-actions,
.tab-toolbar,
.signal-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.signal-switch-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--qp-accent-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-accent-bg);
  color: var(--qp-text);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}

.signal-switch-pill.disabled {
  border-color: var(--qp-border);
  background: var(--qp-panel-2);
  color: var(--qp-muted);
}

.detail-metrics {
  display: grid;
  grid-template-columns: repeat(6, minmax(120px, 1fr));
  gap: 8px;
}

.terminal-panel {
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.detail-body {
  padding: 0 13px 13px;
}

.status-layout {
  display: grid;
  grid-template-columns: minmax(280px, 0.8fr) minmax(0, 1.2fr);
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.state-card {
  min-width: 0;
  padding: 13px 14px;
  background: var(--qp-panel);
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

.target-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.target-row > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
  font-size: var(--qp-font-caption);
}

.execution-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  margin-top: 14px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-border);
}

.execution-grid > div {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  background: var(--qp-panel-2);
}

.execution-grid span,
.muted {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.execution-grid strong {
  color: var(--qp-text-2);
  font-family: var(--qp-font-data);
  font-size: 13px;
}

.run-error {
  margin-top: 10px;
}

.symbol-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--qp-text);
  font: inherit;
  cursor: pointer;
}

.symbol-link:hover {
  color: var(--qp-accent);
}

.symbol-link__hint {
  padding: 0 4px;
  border: 1px solid var(--qp-border-2);
  border-radius: 3px;
  color: var(--qp-muted);
  font-size: 10px;
  line-height: 15px;
}

.symbol-link:hover .symbol-link__hint {
  border-color: var(--qp-accent-border);
  color: var(--qp-accent-text);
  background: var(--qp-accent-bg);
}

.tab-toolbar {
  justify-content: space-between;
  padding: 8px 2px 10px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.signal-expand {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 8px;
  padding: 8px 18px;
}

.signal-target {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  font-size: var(--qp-font-caption);
}

.signal-target__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}

.signal-target__head strong {
  font-size: var(--qp-font-body-sm);
}

.signal-target__tag {
  color: var(--qp-muted-2);
}

.signal-target__line {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.signal-target .mono {
  color: var(--qp-muted-2);
}

.pnl-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.pnl-summary {
  display: grid;
  grid-template-columns: repeat(5, minmax(120px, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}

.runtime-logs {
  display: flex;
  max-height: 520px;
  flex-direction: column;
  gap: 4px;
  overflow: auto;
}

.log-line {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 10px;
  padding: 7px 9px;
  border-bottom: 1px solid var(--qp-border);
  color: var(--qp-muted);
  font-family: var(--qp-font-data);
  font-size: 10.5px;
}

.log-line.error p {
  color: var(--qp-danger);
}

.log-line p {
  margin: 0;
}

.mono {
  font-family: var(--qp-font-mono);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}

.empty-detail {
  min-height: 440px;
  display: grid;
  place-items: center;
}

@media (max-width: 1200px) {
  .detail-metrics {
    grid-template-columns: repeat(3, minmax(120px, 1fr));
  }

  .pnl-summary {
    grid-template-columns: repeat(3, minmax(120px, 1fr));
  }
}

@media (max-width: 900px) {
  .runtime-hero {
    align-items: flex-start;
    flex-direction: column;
  }

  .status-layout {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .detail-metrics,
  .pnl-summary,
  .execution-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .tab-toolbar,
  .signal-actions {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
