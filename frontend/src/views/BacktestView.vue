<script setup lang="ts">
/**
 * 回测中心：回测列表 + 新建回测。
 *
 * 列表支持按标的 / 名称（输入「600」即列出 600 开头的标的）、市场、状态筛选，
 * 点击任意一行进入独立的回测报告页 `/backtests/{run_id}`，
 * 报告页里再展开评测指标、收益曲线与回撤、成交订单、K 线买卖点与回测日志。
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { backtestApi } from '@/api'
import { useBacktestStore } from '@/stores/backtest'
import BacktestForm from '@/components/BacktestForm.vue'
import { dateTime } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { registerRefresh } from '@/utils/refreshScheduler'
import type { BacktestJob, BacktestResult, BacktestRunSummary, MarketKey } from '@/types'

const route = useRoute()
const router = useRouter()
const store = useBacktestStore()

const createVisible = ref(false)
const presetStrategyId = ref<number | null>(null)
const strategyFilter = ref<number | null>(null)
const pageSize = ref(20)
const activePanel = ref<'history' | 'jobs'>('history')
const sortBy = ref<'created_at' | 'total_return' | 'live_status'>('created_at')
const sortOrder = ref<'asc' | 'desc'>('desc')
let stopJobRefresh: (() => void) | null = null
let releasePageRefresh: (() => void) | null = null

const filters = reactive<{ keyword: string; market: MarketKey | undefined; status: string | undefined }>({
  keyword: '',
  market: undefined,
  status: undefined,
})

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '外汇', value: 'forex' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
]

const statusOptions = [
  { label: '成功', value: 'success' },
  { label: '失败', value: 'failed' },
]

const statusTone: Record<string, 'success' | 'warning' | 'danger' | 'info'> = {
  success: 'success',
  failed: 'danger',
  running: 'warning',
  pending: 'info',
  queued: 'info',
  cancelled: 'info',
}

const statusText: Record<string, string> = {
  success: '成功',
  failed: '失败',
  running: '运行中',
  pending: '等待中',
  queued: '排队中',
  cancelled: '已取消',
}

const liveTone: Record<string, 'success' | 'warning' | 'info'> = {
  live: 'success',
  published: 'warning',
  none: 'info',
}

const liveText: Record<string, string> = {
  live: '已实盘',
  published: '已发布',
  none: '未实盘',
}

const liveHint: Record<string, string> = {
  live: '已发布到运行中心，仿真账户运行中',
  published: '已发布到运行中心，当前已停止',
  none: '尚未发布到运行中心',
}

const recentJobs = computed(() => store.jobs.slice(0, 10))
const runningJobCount = computed(
  () => store.jobs.filter((item) => item.status === 'running').length,
)
const queuedJobCount = computed(
  () => store.jobs.filter((item) => item.status === 'queued').length,
)

function marketLabel(value: string): string {
  return markets.find((item) => item.value === value)?.label ?? value
}

function percent(value: number | undefined, digits = 2): string {
  return `${((value ?? 0) * 100).toFixed(digits)}%`
}

function load(page = 1) {
  void store.loadHistory({
    strategy_id: strategyFilter.value ?? undefined,
    keyword: filters.keyword.trim() || undefined,
    market: filters.market,
    status: filters.status,
    page,
    page_size: pageSize.value,
    sort_by: sortBy.value,
    sort_order: sortOrder.value,
  })
}

function onSortChange({ prop, order }: { prop: string; order: 'ascending' | 'descending' | null }) {
  if (!order) {
    sortBy.value = 'created_at'
    sortOrder.value = 'desc'
  } else if (prop === 'total_return') {
    sortBy.value = 'total_return'
    sortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  } else if (prop === 'live_status') {
    sortBy.value = 'live_status'
    sortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  } else {
    sortBy.value = 'created_at'
    sortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  }
  load(1)
}

function search() {
  load(1)
}

function reset() {
  filters.keyword = ''
  filters.market = undefined
  filters.status = undefined
  strategyFilter.value = null
  if (route.query.strategy_id) void router.replace({ path: '/backtests' })
  load(1)
}

function openCreate() {
  presetStrategyId.value = strategyFilter.value
  createVisible.value = true
}

function openReport(row: BacktestRunSummary) {
  void router.push({ name: 'backtest-report', params: { id: row.run_id } })
}

function openJobReport(job: BacktestJob) {
  if (job.run_id) void router.push({ name: 'backtest-report', params: { id: job.run_id } })
}

async function cancelTask(job: BacktestJob) {
  try {
    await store.cancelJob(job.job_id)
    ElMessage.success('已请求取消任务')
    await store.loadJobs()
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '取消任务失败')
  }
}

function jobLabel(job: BacktestJob) {
  return job.payload.name || (job.payload.strategy_id ? `策略 #${job.payload.strategy_id}` : '临时策略')
}

function priorityText(priority: number) {
  if (priority >= 80) return '最高'
  if (priority >= 30) return '较高'
  return '普通'
}

async function remove(row: BacktestRunSummary) {
  try {
    await ElMessageBox.confirm(
      `确认删除回测 #${row.run_id}（${row.symbol}）？删除后无法恢复。`,
      '删除确认',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await backtestApi.remove(row.run_id)
    ElMessage.success('已删除')
    load(store.query.page ?? 1)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '删除失败')
  }
}

function onCreated(result: BacktestResult) {
  createVisible.value = false
  load(1)
  if (result?.run_id) void router.push({ name: 'backtest-report', params: { id: result.run_id } })
}

onMounted(() => {
  const queryId = Number(route.query.strategy_id)
  if (queryId) strategyFilter.value = queryId
  const keyword = route.query.keyword
  if (typeof keyword === 'string') filters.keyword = keyword
  load(1)
  void store.loadJobs()
  releasePageRefresh = registerPageRefresh(async () => {
    load(store.query.page ?? 1)
    await store.loadJobs()
  })
  stopJobRefresh = registerRefresh('backtest:jobs', () => store.loadJobs(), {
    intervalMs: 5000,
  })
})

onUnmounted(() => {
  releasePageRefresh?.()
  stopJobRefresh?.()
})
</script>

<template>
  <div class="backtests page-stack">
    <section class="backtest-toolbar">
      <div class="toolbar-copy">
        <strong>{{ store.historyTotal }} 条回测记录</strong>
        <span>点击名称查看指标、成交订单与 K 线买卖点</span>
      </div>
      <div class="head-actions">
        <div class="segmented-control" aria-label="回测视图">
          <button
            type="button"
            :class="{ active: activePanel === 'history' }"
            @click="activePanel = 'history'"
          >
            历史回测 {{ store.historyTotal }}
          </button>
          <button
            type="button"
            :class="{ active: activePanel === 'jobs' }"
            @click="activePanel = 'jobs'"
          >
            任务队列 {{ runningJobCount + queuedJobCount }}
          </button>
        </div>
        <el-tag v-if="strategyFilter" closable type="info" effect="plain" @close="reset">
          仅看策略 #{{ strategyFilter }}
        </el-tag>
        <el-button :loading="store.loadingHistory" @click="load(store.query.page ?? 1)">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
        <el-button type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建回测
        </el-button>
      </div>
    </section>

    <el-alert
      v-if="store.error"
      type="error"
      :closable="false"
      show-icon
      :title="store.error"
    >
      <el-button size="small" @click="load(store.query.page ?? 1)">重试</el-button>
    </el-alert>

    <div class="surface-group backtest-groups">
    <el-card v-show="activePanel === 'jobs'" shadow="never">
      <template #header>
        <div class="task-head">
          <span class="section-title">异步任务队列</span>
          <div class="task-actions">
            <el-tag size="small" effect="plain" type="info">
              运行中 {{ runningJobCount }} · 排队 {{ queuedJobCount }}
            </el-tag>
            <el-button size="small" :loading="store.loadingJobs" @click="store.loadJobs">
              <el-icon><Refresh /></el-icon>刷新任务
            </el-button>
          </div>
        </div>
      </template>
      <el-table :data="recentJobs" size="small" style="width: 100%">
        <el-table-column label="任务 / 策略" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono">{{ row.job_id.slice(0, 8) }}</span>
            <span class="task-name">{{ jobLabel(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTone[row.status] ?? 'info'" effect="dark">
              {{ statusText[row.status] ?? row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="优先级" width="90" align="right">
          <template #default="{ row }">{{ priorityText(row.priority) }}</template>
        </el-table-column>
        <el-table-column label="Worker / 尝试" width="150" align="center" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.worker_id ? row.worker_id.slice(-8) : '--' }} · {{ row.attempts }} 次
          </template>
        </el-table-column>
        <el-table-column label="市场 / 标的" width="150" align="center">
          <template #default="{ row }">
            {{ row.payload.market ?? '--' }} · {{ row.payload.symbol ?? '--' }}
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ dateTime(row.created_at) || '--' }}</template>
        </el-table-column>
        <el-table-column label="说明" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.error || (row.run_id ? `结果 #${row.run_id}` : '') || '--' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right" align="center">
          <template #default="{ row }">
            <el-button v-if="row.run_id" size="small" link type="primary" @click="openJobReport(row)">
              报告
            </el-button>
            <el-button
              v-if="row.status === 'queued' || row.status === 'running'"
              size="small"
              link
              type="danger"
              @click="cancelTask(row)"
            >
              取消
            </el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无异步回测任务" :image-size="54" />
        </template>
      </el-table>
    </el-card>

    <el-card v-show="activePanel === 'history'" shadow="never">
      <div class="toolbar">
        <el-input
          v-model="filters.keyword"
          placeholder="标的代码 / 名称，如 600"
          clearable
          style="width: 240px"
          @keyup.enter="search"
          @clear="search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filters.market" placeholder="全部市场" clearable style="width: 140px" @change="search">
          <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-select v-model="filters.status" placeholder="全部状态" clearable style="width: 140px" @change="search">
          <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button :loading="store.loadingHistory" @click="search">查询</el-button>
        <el-button text @click="reset">重置</el-button>
      </div>

      <el-table
        v-loading="store.loadingHistory"
        :data="store.history"
        style="width: 100%"
        @sort-change="onSortChange"
      >
        <el-table-column prop="run_id" label="ID" width="70" align="right" />
        <el-table-column label="回测名称" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">
            <el-link type="primary" @click="openReport(row)">{{ row.name || `回测 #${row.run_id}` }}</el-link>
            <div class="desc">{{ marketLabel(row.market) }} · {{ row.symbol }} · {{ row.period }} · {{ row.engine }}</div>
          </template>
        </el-table-column>
        <el-table-column label="标的" width="120">
          <template #default="{ row }">{{ row.symbol }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTone[row.status] ?? 'info'" effect="dark">
              {{ statusText[row.status] ?? row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="live_status" label="实盘" width="100" align="center" sortable="custom">
          <template #default="{ row }">
            <el-tooltip
              :content="liveHint[row.live_status ?? 'none'] ?? liveHint.none"
              placement="top"
            >
              <el-tag
                size="small"
                :type="liveTone[row.live_status ?? 'none'] ?? 'info'"
                effect="plain"
              >
                {{ liveText[row.live_status ?? 'none'] ?? '未实盘' }}
              </el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column prop="total_return" label="总收益" width="120" align="right" sortable="custom">
          <template #default="{ row }">
            <span :class="row.total_return >= 0 ? 'up' : 'down'">{{ percent(row.total_return) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="夏普" width="90" align="right">
          <template #default="{ row }">{{ (row.sharpe_ratio ?? 0).toFixed(2) }}</template>
        </el-table-column>
        <el-table-column label="最大回撤" width="110" align="right">
          <template #default="{ row }">{{ percent(row.max_drawdown) }}</template>
        </el-table-column>
        <el-table-column label="成交" width="80" align="right">
          <template #default="{ row }">{{ row.trade_count ?? 0 }} 笔</template>
        </el-table-column>
        <el-table-column label="耗时" width="90" align="right">
          <template #default="{ row }">{{ (row.duration_ms ?? 0).toFixed(0) }} ms</template>
        </el-table-column>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ dateTime(row.created_at) || '--' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right" align="center">
          <template #default="{ row }">
            <el-button size="small" link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无回测记录，点右上角「新建回测」跑一次" :image-size="70" />
        </template>
      </el-table>

      <div class="pager">
        <el-pagination
          background
          layout="total, sizes, prev, pager, next"
          :total="store.historyTotal"
          :current-page="store.query.page ?? 1"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          @current-change="(page: number) => load(page)"
          @size-change="(size: number) => { pageSize = size; load(1) }"
        />
      </div>
    </el-card>
    </div>

    <el-drawer
      v-model="createVisible"
      title="新建回测"
      size="min(560px, 100vw)"
      :destroy-on-close="true"
    >
      <BacktestForm :strategy-id="presetStrategyId" @done="onCreated" />
    </el-drawer>
  </div>
</template>

<style scoped>
.backtests {
  display: flex;
  flex-direction: column;
}

.backtest-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: var(--qp-radius-sm);
  border: 1px solid var(--qp-border);
  background: var(--qp-panel);
}

.toolbar-copy {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.toolbar-copy strong {
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 16px;
  font-weight: 600;
}

.toolbar-copy span {
  color: var(--qp-muted);
  font-size: 12px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.desc {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.backtest-groups :deep(.el-tag__content) {
  font-size: var(--qp-font-caption);
}

.task-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.task-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mono {
  font-family: var(--qp-font-mono);
  color: var(--qp-accent-text);
}

.task-name {
  margin-left: 9px;
}

@media (max-width: 700px) {
  .task-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .toolbar :deep(.el-input),
  .toolbar :deep(.el-select) {
    width: 100% !important;
  }

  .toolbar :deep(.el-button) {
    flex: 1 1 auto;
  }
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

@media (max-width: 700px) {
  .pager {
    justify-content: flex-start;
  }

  .pager :deep(.el-pagination) {
    flex-wrap: wrap;
    row-gap: 6px;
  }

  .pager :deep(.el-pagination__sizes) {
    display: none;
  }
}
</style>
