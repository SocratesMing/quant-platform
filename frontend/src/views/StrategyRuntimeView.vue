<script setup lang="ts">
/** Simulation strategy index. Detail views live at /runtime/simulations/:id. */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { runtimeApi } from '@/api'
import DataFreshness from '@/components/DataFreshness.vue'
import MetricCard from '@/components/MetricCard.vue'
import { SIMULATION_OPERATIONAL_REFRESH_MS } from '@/config/simulation'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { registerRefresh } from '@/utils/refreshScheduler'
import { compact, dateTimeShort } from '@/utils/format'
import type {
  LiveTradingStatus,
  SimulationAccount,
  SimulationStatus,
  SimulationSummary,
} from '@/types'

const route = useRoute()
const router = useRouter()
const activeMode = ref<'simulation' | 'live'>('simulation')
const accounts = ref<SimulationAccount[]>([])
const summary = ref<SimulationSummary | null>(null)
const liveStatus = ref<LiveTradingStatus | null>(null)
const loading = ref(false)
const loadError = ref('')
const keyword = ref('')
const statusFilter = ref<'all' | SimulationStatus>('all')
const togglingSignalIds = ref<Record<number, boolean>>({})
const lastLoadedAt = ref<number | null>(null)
let stopRefresh: (() => void) | null = null
let releasePageRefresh: (() => void) | null = null

const signalEnabledCount = computed(
  () => accounts.value.filter((account) => account.execution.signal_push_enabled !== false).length,
)

function isSignalPushEnabled(account: SimulationAccount): boolean {
  return account.execution.signal_push_enabled !== false
}

async function toggleSignalPush(account: SimulationAccount, enabled: boolean): Promise<void> {
  if (togglingSignalIds.value[account.id] || account.status === 'superseded') return
  togglingSignalIds.value = { ...togglingSignalIds.value, [account.id]: true }
  try {
    const updated = await runtimeApi.updateSignalPush(account.id, { enabled })
    accounts.value = accounts.value.map((item) => (item.id === updated.id ? updated : item))
    ElMessage.success(`${updated.name}：信号发送已${enabled ? '开启' : '关闭'}`)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '切换信号发送开关失败')
  } finally {
    const next = { ...togglingSignalIds.value }
    delete next[account.id]
    togglingSignalIds.value = next
  }
}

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

const filteredAccounts = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return accounts.value.filter((account) => {
    if (statusFilter.value !== 'all' && account.status !== statusFilter.value) return false
    if (!text) return true
    return [account.name, account.symbol, account.market, account.strategy_id]
      .filter((value) => value != null)
      .some((value) => String(value).toLowerCase().includes(text))
  })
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

async function load(showLoading = true): Promise<void> {
  if (showLoading) loading.value = true
  loadError.value = ''
  try {
    const [nextSummary, nextAccounts, live] = await Promise.all([
      runtimeApi.summary(),
      runtimeApi.simulations(false),
      runtimeApi.liveStatus(),
    ])
    summary.value = nextSummary
    accounts.value = nextAccounts
    liveStatus.value = live
    lastLoadedAt.value = Date.now()
  } catch (error) {
    loadError.value = (error as { message?: string }).message ?? '仿真策略列表读取失败'
    if (showLoading) ElMessage.error(loadError.value)
  } finally {
    if (showLoading) loading.value = false
  }
}

function openDetail(account: SimulationAccount): void {
  void router.push(`/runtime/simulations/${account.id}`)
}

function openSignals(account: SimulationAccount): void {
  void router.push(`/runtime/simulations/${account.id}/signals`)
}

function rowClassName({ row }: { row: SimulationAccount }): string {
  return row.status === 'superseded' ? 'row-superseded' : ''
}

onMounted(async () => {
  const legacyId = Number(route.query.simulation)
  if (Number.isFinite(legacyId) && legacyId > 0) {
    await router.replace(`/runtime/simulations/${legacyId}`)
    return
  }
  await load()
  releasePageRefresh = registerPageRefresh(() => load())
  stopRefresh = registerRefresh('runtime:simulation-list', () => load(false), {
    intervalMs: SIMULATION_OPERATIONAL_REFRESH_MS,
  })
})

onUnmounted(() => {
  releasePageRefresh?.()
  stopRefresh?.()
})
</script>

<template>
  <div class="runtime-index" v-loading="loading">
    <section class="runtime-hero">
      <div>
        <div class="eyebrow">STRATEGY OPS</div>
        <h1>策略运行中心</h1>
        <p>
          这里只展示已发布到仿真的策略。策略信号按账户轮询间隔求值，闲置仓位的损益与权益默认每
          30 分钟更新一次。
        </p>
      </div>
      <div class="hero-actions">
        <el-tag :type="summary?.running ? 'success' : 'info'" effect="plain">
          {{ summary?.running ?? '--' }} 个仿真运行中
        </el-tag>
        <el-tag :type="signalEnabledCount ? 'primary' : 'info'" effect="plain">
          信号发送
          {{ accounts.length ? `${signalEnabledCount} / ${accounts.length}` : '--' }}
        </el-tag>
        <el-button :loading="loading" @click="load()">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
        <el-button @click="router.push('/backtests')">
          <el-icon><Upload /></el-icon>回测中发布
        </el-button>
      </div>
    </section>

    <div class="mode-switch">
      <button type="button" :class="{ active: activeMode === 'simulation' }" @click="activeMode = 'simulation'">
        <el-icon><Cpu /></el-icon>
        <span>仿真交易</span>
        <el-tag size="small" effect="plain">{{ summary?.total ?? 0 }}</el-tag>
      </button>
      <button type="button" :class="{ active: activeMode === 'live' }" @click="activeMode = 'live'">
        <el-icon><Connection /></el-icon>
        <span>实盘交易</span>
        <el-tag size="small" type="info" effect="plain">未接入</el-tag>
      </button>
    </div>

    <template v-if="activeMode === 'simulation'">
      <div class="summary-grid">
        <MetricCard label="仿真策略" :value="summary?.total ?? '--'" unit="个" />
        <MetricCard label="运行 / 停止" :value="summary ? `${summary.running} / ${summary.stopped}` : '--'" />
        <MetricCard label="总权益" :value="compact(summary?.total_equity)" unit="元" tone="accent" />
        <MetricCard
          label="累计损益"
          :value="n(summary?.total_pnl)"
          unit="元"
          :tone="(summary?.total_pnl ?? 0) >= 0 ? 'up' : 'down'"
        />
        <MetricCard label="头寸 / 订单" :value="summary ? `${summary.position_count} / ${summary.order_count}` : '--'" />
        <MetricCard label="已落库信号" :value="summary?.signal_count ?? '--'" unit="条" />
      </div>

      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" />

      <section class="terminal-panel strategy-index-panel">
        <header class="terminal-panel__header">
          <div>
            <div class="terminal-panel__title">仿真策略列表</div>
            <div class="terminal-panel__meta">
              当前发布 {{ accounts.length }} 个，筛选后 {{ filteredAccounts.length }} 个
            </div>
            <DataFreshness
              :updated-at="lastLoadedAt"
              :loading="loading"
              :stale="Boolean(loadError)"
            />
          </div>
          <div class="list-tools">
            <el-input
              v-model="keyword"
              clearable
              placeholder="策略名称 / 标的代码 / 账户 ID"
              style="width: 210px"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
            <el-select v-model="statusFilter" style="width: 118px">
              <el-option label="全部状态" value="all" />
              <el-option label="运行中" value="running" />
              <el-option label="已停止" value="stopped" />
              <el-option label="异常" value="error" />
              <el-option label="历史版本" value="superseded" />
            </el-select>
          </div>
        </header>

        <template v-if="filteredAccounts.length">
          <el-table
            :data="filteredAccounts"
            row-key="id"
            size="small"
            class="strategy-table"
            :row-class-name="rowClassName"
            @row-click="openDetail"
          >
          <el-table-column label="策略 / 账户" min-width="260" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="cell-title">{{ row.name }}</div>
              <div class="cell-meta">
                账户 #{{ row.id }} · 代码 v{{ row.strategy_version_no }} · 回测 #{{ row.backtest_run_id ?? '--' }}
              </div>
              <div v-if="row.last_error" class="row-error" :title="row.last_error">
                {{ row.last_error }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="92" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="statusTone[row.status]" effect="plain">
                {{ statusText[row.status] ?? row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="发送信号" width="96" align="center">
            <template #default="{ row }">
              <div @click.stop>
                <el-switch
                  :model-value="isSignalPushEnabled(row)"
                  size="small"
                  :loading="Boolean(togglingSignalIds[row.id])"
                  :disabled="row.status === 'superseded'"
                  :aria-label="`${row.name} 发送信号开关`"
                  @change="(val: string | number | boolean) => toggleSignalPush(row, Boolean(val))"
                />
              </div>
            </template>
          </el-table-column>
          <el-table-column label="市场 / 标的" width="170" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.market }} / {{ row.symbol }}
              <div class="cell-meta">{{ row.period }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="equity" label="账户权益" width="120" align="right" sortable>
            <template #default="{ row }">{{ n(row.equity) }}</template>
          </el-table-column>
          <el-table-column prop="total_return" label="累计收益" width="110" align="right" sortable>
            <template #default="{ row }">
              <span :class="row.total_return >= 0 ? 'up' : 'down'">{{ pct(row.total_return) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="头寸 / 订单 / 信号" width="160" align="center">
            <template #default="{ row }">
              {{ row.position_count }} / {{ row.order_count }} / {{ row.signal_count }}
            </template>
          </el-table-column>
          <el-table-column label="最近运行" width="150">
            <template #default="{ row }">
              {{ dateTimeShort(row.last_run_at) || '尚未运行' }}
            </template>
          </el-table-column>
          <el-table-column label="最近信号" width="150">
            <template #default="{ row }">
              {{ dateTimeShort(row.last_signal_time) || '等待首次求值' }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="130" fixed="right" align="center">
            <template #default="{ row }">
              <el-button size="small" link type="primary" @click.stop="openSignals(row)">
                信号
              </el-button>
              <el-button size="small" link @click.stop="openDetail(row)">
                详情
              </el-button>
            </template>
          </el-table-column>
          </el-table>

          <div class="mobile-account-list">
            <article
              v-for="row in filteredAccounts"
              :key="`mobile-${row.id}`"
              class="mobile-account-card"
              :class="{ superseded: row.status === 'superseded' }"
              @click="openDetail(row)"
            >
              <header>
                <div class="mobile-account-title">
                  <strong>{{ row.name }}</strong>
                  <span>账户 #{{ row.id }} · v{{ row.strategy_version_no }}</span>
                </div>
                <el-tag size="small" :type="statusTone[row.status]" effect="plain">
                  {{ statusText[row.status] ?? row.status }}
                </el-tag>
              </header>

              <div class="mobile-account-metrics">
                <div>
                  <span>账户权益</span>
                  <strong>{{ n(row.equity) }}</strong>
                </div>
                <div>
                  <span>累计收益</span>
                  <strong :class="row.total_return >= 0 ? 'up' : 'down'">
                    {{ pct(row.total_return) }}
                  </strong>
                </div>
                <div>
                  <span>头寸 / 订单</span>
                  <strong>{{ row.position_count }} / {{ row.order_count }}</strong>
                </div>
              </div>

              <div class="mobile-account-meta">
                <span>{{ row.market }} / {{ row.symbol }}</span>
                <span>最近信号 {{ dateTimeShort(row.last_signal_time) || '等待首次求值' }}</span>
              </div>

              <footer>
                <label @click.stop>
                  <el-switch
                    :model-value="isSignalPushEnabled(row)"
                    size="small"
                    :loading="Boolean(togglingSignalIds[row.id])"
                    :disabled="row.status === 'superseded'"
                    :aria-label="`${row.name} 发送信号开关`"
                    @change="(val: string | number | boolean) => toggleSignalPush(row, Boolean(val))"
                  />
                  <span>发送信号</span>
                </label>
                <div>
                  <el-button size="small" @click.stop="openSignals(row)">信号</el-button>
                  <el-button size="small" type="primary" plain @click.stop="openDetail(row)">
                    详情
                  </el-button>
                </div>
              </footer>
            </article>
          </div>
        </template>

        <el-empty
          v-else
          :description="loadError ? '仿真数据未加载，请检查服务后重试' : '没有符合条件的仿真策略，请从回测报告发布'"
          :image-size="76"
        >
          <el-button v-if="loadError" type="primary" @click="load()">重新加载</el-button>
          <el-button v-else type="primary" @click="router.push('/backtests')">前往回测中心</el-button>
        </el-empty>
      </section>
    </template>

    <section v-else class="live-placeholder terminal-panel">
      <div class="live-badge"><el-icon><Connection /></el-icon></div>
      <h2>实盘交易暂未接入</h2>
      <p>
        运行中心已为实盘保留入口。接入券商网关、资金账户、风控审批和交易权限后，
        实盘将复用仿真订单、头寸、信号与损益视图，但会使用独立账本和二次确认流程。
      </p>
      <el-descriptions :column="2" border class="live-status">
        <el-descriptions-item label="当前状态">
          <el-tag type="info">{{ liveStatus?.status ?? 'not_configured' }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="说明">{{ liveStatus?.reason ?? '实盘交易暂未接入' }}</el-descriptions-item>
      </el-descriptions>
    </section>
  </div>
</template>

<style scoped>
.runtime-index {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.runtime-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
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

.runtime-hero p {
  max-width: 760px;
  margin: 6px 0 0;
  color: var(--qp-muted);
  font-size: 12px;
  line-height: 1.6;
}

.hero-actions,
.list-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mode-switch {
  display: flex;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
  align-self: flex-start;
}

.mode-switch button {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 13px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  color: var(--qp-muted);
  background: transparent;
  cursor: pointer;
}

.mode-switch button.active {
  color: var(--qp-text);
  background: var(--qp-panel);
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
}

.summary-grid {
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

.terminal-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 13px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
}

.terminal-panel__title {
  color: var(--qp-text);
  font-size: 13px;
  font-weight: 600;
}

.terminal-panel__meta {
  margin-top: 2px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.strategy-index-panel {
  padding-bottom: 0;
}

.strategy-table {
  width: 100%;
}

.mobile-account-list {
  display: none;
}

.mobile-account-card {
  padding: 12px;
  border-bottom: 1px solid var(--qp-border);
  cursor: pointer;
}

.mobile-account-card.superseded {
  opacity: 0.58;
}

.mobile-account-card header,
.mobile-account-card footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.mobile-account-title {
  min-width: 0;
}

.mobile-account-title strong,
.mobile-account-title span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-account-title strong {
  color: var(--qp-text);
  font-size: 13px;
}

.mobile-account-title span,
.mobile-account-metrics span,
.mobile-account-meta {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.mobile-account-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  margin: 10px 0;
  background: var(--qp-border);
}

.mobile-account-metrics > div {
  min-width: 0;
  padding: 8px;
  background: var(--qp-panel-2);
}

.mobile-account-metrics span,
.mobile-account-metrics strong {
  display: block;
}

.mobile-account-metrics strong {
  margin-top: 2px;
  overflow: hidden;
  color: var(--qp-text);
  font-family: var(--qp-font-data);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-account-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.mobile-account-card footer label {
  display: inline-flex;
  min-height: 36px;
  align-items: center;
  gap: 7px;
  color: var(--qp-muted);
  font-size: 11px;
}

.mobile-account-card footer > div {
  display: flex;
  gap: 6px;
}

.strategy-table :deep(.el-table__body tr) {
  cursor: pointer;
}

.strategy-table :deep(.el-table__row.row-superseded) {
  opacity: 0.55;
}

.cell-title {
  overflow: hidden;
  color: var(--qp-text);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cell-meta {
  overflow: hidden;
  margin-top: 2px;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.row-error {
  overflow: hidden;
  max-width: 320px;
  margin-top: 3px;
  color: var(--qp-danger);
  font-size: var(--qp-font-caption);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}

.live-placeholder {
  max-width: 860px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 52px 34px;
  text-align: center;
}

.live-badge {
  display: grid;
  width: 58px;
  height: 58px;
  place-items: center;
  border-radius: 50%;
  color: var(--qp-muted);
  background: var(--qp-panel-2);
  font-size: 26px;
}

.live-placeholder h2 {
  margin: 4px 0 0;
  color: var(--qp-text);
}

.live-placeholder p {
  max-width: 650px;
  margin: 0;
  color: var(--qp-muted);
  line-height: 1.7;
}

.live-status {
  width: 100%;
  margin-top: 10px;
  text-align: left;
}

@media (max-width: 1200px) {
  .summary-grid {
    grid-template-columns: repeat(3, minmax(120px, 1fr));
  }
}

@media (max-width: 850px) {
  .runtime-hero {
    align-items: flex-start;
    flex-direction: column;
  }

  .terminal-panel__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .list-tools {
    width: 100%;
  }

  .summary-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .strategy-table {
    display: none;
  }

  .mobile-account-list {
    display: block;
  }

  .row-error {
    max-width: 220px;
  }
}
</style>
