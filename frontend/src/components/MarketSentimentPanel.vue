<script setup lang="ts">
/**
 * 市场情绪与资金面板（行情中心主体）。
 *
 * 行情中心不再盯着单个标的，而是展示「一个市场」的情绪与资金：
 * 涨跌家数 / 涨跌分布 / 涨停跌停 / 市场活跃度 / 成交额 / 主力资金 /
 * 领涨领跌榜与板块资金榜，每一行都能下钻到详情页。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { marketApi } from '@/api'
import MetricCard from '@/components/MetricCard.vue'
import { blockIssues, dateTime } from '@/utils/format'
import { markRefreshed, registerRefresh } from '@/utils/refreshScheduler'
import { readSnapshot, writeSnapshot } from '@/utils/snapshotCache'
import type { MarketKey, MarketSentiment, MarketSentimentItem } from '@/types'

const props = withDefaults(
  defineProps<{
    market: MarketKey
    rankingLimit?: number
    autoRefreshSeconds?: number
    /** 行情中心工具栏的「刷新」按钮递增此值。 */
    refreshSignal?: number
  }>(),
  { rankingLimit: 10, autoRefreshSeconds: 60, refreshSignal: 0 },
)

/* ------------------------------------------------------------------ 跨页面缓存
 * 面板会随路由切换反复挂载。数据放在模块级 + localStorage 里，
 * 回到行情中心时先用上一份结果渲染，只有过期才后台刷新，不再每次盖骨架屏。 */
interface CachedSentiment {
  data: MarketSentiment
  savedAt: number
}

const CACHE_TTL_MS = 60_000
const STORAGE_PREFIX = 'qp:sentiment:'
const STORAGE_MAX_AGE_MS = 30 * 60_000
const cache = new Map<string, CachedSentiment>()

function cacheKey(market: MarketKey, limit: number): string {
  return `${market}:${limit}`
}

function currentKey(): string {
  return cacheKey(props.market, props.rankingLimit)
}

function readCache(key: string): CachedSentiment | null {
  const memory = cache.get(key)
  if (memory) return memory
  const stored = readSnapshot<MarketSentiment>(`${STORAGE_PREFIX}${key}`, STORAGE_MAX_AGE_MS)
  if (!stored || !stored.value?.breadth) return null
  const entry: CachedSentiment = { data: stored.value, savedAt: stored.savedAt }
  cache.set(key, entry)
  return entry
}

const router = useRouter()
const initial = readCache(currentKey())
const data = ref<MarketSentiment | null>(initial?.data ?? null)
const loadedAt = ref(initial?.savedAt ?? 0)
const loading = ref(false)
const loadError = ref('')
let stopRefresh: (() => void) | null = null
let loadRequestId = 0

/** 首次加载还没有任何数据时才盖遮罩；后续刷新只在按钮上转圈，不挡住已看到的内容。 */
const firstLoading = computed(() => loading.value && !data.value)

const breadth = computed(() => data.value?.breadth)
const capital = computed(() => data.value?.capital)
const scopeTag = computed(() => {
  if (data.value?.scope === 'market') return { text: '全市场口径', type: 'success' as const }
  if (data.value?.scope === 'sample') return { text: '采样口径', type: 'warning' as const }
  return { text: '暂无数据', type: 'info' as const }
})

const capitalUnit = computed(() => {
  if (props.market === 'us_stock') return '美元'
  if (props.market === 'hk_stock') return '港元'
  if (props.market === 'forex') return '报价货币'
  return '元'
})

const issues = computed(() =>
  blockIssues(data.value?.errors).map(([key, message]) => `${key}：${message}`),
)

/** 涨跌分布条的百分比宽度 */
const distribution = computed(() => {
  const total = breadth.value?.total ?? 0
  const ratio = (value: number | undefined): number => (total ? (Number(value ?? 0) / total) * 100 : 0)
  return {
    up: ratio(breadth.value?.up),
    flat: ratio(breadth.value?.flat),
    down: ratio(breadth.value?.down),
  }
})

function fmt(value: number | null | undefined, digits = 2): string {
  if (value === undefined || value === null) return '--'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function pct(value: number | null | undefined): string {
  if (value === undefined || value === null) return '--'
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`
}

function money(value: number | null | undefined): string {
  if (value === undefined || value === null) return '--'
  const abs = Math.abs(value)
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)} 万亿`
  if (abs >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (abs >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

function volume(value: number | null | undefined): string {
  if (value === undefined || value === null || value <= 0) return '--'
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (value >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

function averagePrice(row: MarketSentimentItem): string {
  if (!row.volume || row.volume <= 0) return '--'
  return fmt(row.amount / row.volume, row.price < 10 ? 4 : 2)
}

function amplitude(row: MarketSentimentItem): string {
  const previous = Number(row.prev_close ?? 0)
  const high = Number(row.high ?? 0)
  const low = Number(row.low ?? 0)
  if (previous <= 0 || high <= 0 || low <= 0) return '--'
  return pct(((high - low) / previous) * 100)
}

function tone(value: number | null | undefined): 'up' | 'down' | 'default' {
  const num = value ?? 0
  if (num > 0) return 'up'
  if (num < 0) return 'down'
  return 'default'
}

async function load(notify = false) {
  const requestId = ++loadRequestId
  const key = currentKey()
  loading.value = true
  try {
    const payload = await marketApi.sentiment(props.market, props.rankingLimit)
    if (requestId === loadRequestId) {
      data.value = payload
      loadedAt.value = Date.now()
      cache.set(key, { data: payload, savedAt: loadedAt.value })
      writeSnapshot(`${STORAGE_PREFIX}${key}`, payload)
      loadError.value = ''
      if (notify) ElMessage.success('市场情绪已刷新')
    }
  } catch (err) {
    if (requestId === loadRequestId) {
      loadError.value = (err as { message?: string }).message ?? '市场情绪加载失败'
      if (notify) ElMessage.error(loadError.value)
    }
  } finally {
    if (requestId === loadRequestId) loading.value = false
  }
}

/** 缓存还在 TTL 内就复用；过期、或整体没取到数据时后台刷新，已有内容不会被骨架屏盖住。 */
async function ensureFresh(): Promise<void> {
  const entry = cache.get(currentKey())
  const missingCore = !entry?.data?.breadth
  if (entry && !missingCore && Date.now() - entry.savedAt <= CACHE_TTL_MS) {
    data.value = entry.data
    loadedAt.value = entry.savedAt
    loading.value = false
    return
  }
  await load()
}

function openStock(row: MarketSentimentItem) {
  const symbol = String(row.symbol ?? '')
  if (!symbol) return
  void router.push({
    path: `/detail/stock/${symbol}`,
    query: { market: props.market, name: row.name ?? '' },
  })
}

function openFundFlow() {
  void router.push('/detail/fund-flow')
}

function openBreadth() {
  void router.push('/detail/breadth')
}

function refreshKey() {
  return `sentiment:${props.market}:${props.rankingLimit}`
}

function restartRefresh() {
  stopRefresh?.()
  stopRefresh = null
  if (props.autoRefreshSeconds <= 0) return
  stopRefresh = registerRefresh(refreshKey(), () => load(), {
    intervalMs: props.autoRefreshSeconds * 1000,
  })
}

async function manualRefresh() {
  await load(true)
  markRefreshed(refreshKey())
}

watch(
  () => [props.market, props.rankingLimit] as const,
  async () => {
    // 切换市场：丢弃在途请求的写入，先换成目标市场自己的缓存。
    loadRequestId += 1
    loading.value = false
    const entry = readCache(currentKey())
    data.value = entry?.data ?? null
    loadedAt.value = entry?.savedAt ?? 0
    loadError.value = ''
    await ensureFresh()
    restartRefresh()
  },
)
watch(() => props.autoRefreshSeconds, restartRefresh)
watch(
  () => props.refreshSignal,
  () => void manualRefresh(),
)

onMounted(async () => {
  await ensureFresh()
  restartRefresh()
})

onUnmounted(() => {
  loadRequestId += 1
  stopRefresh?.()
})
</script>

<template>
  <div
    class="sentiment-panel"
    v-loading="firstLoading"
    element-loading-text="正在获取市场情绪（首次取数较慢）…"
  >
    <el-card shadow="never">
      <div class="head">
        <div class="title">
          <el-tag size="small" effect="plain" :type="scopeTag.type">{{ scopeTag.text }}</el-tag>
          <el-tag v-if="data?.as_of" size="small" effect="plain" type="info">数据时间 {{ dateTime(data.as_of) }}</el-tag>
          <el-tag v-if="loading && data" size="small" effect="plain" type="info">
            <el-icon class="spin"><Loading /></el-icon>后台刷新中
          </el-tag>
        </div>
        <div class="head-right">
          <span class="muted">{{ data?.scope_note || data?.note || '' }}</span>
          <el-button :loading="loading" @click="manualRefresh">
            <el-icon><Refresh /></el-icon>刷新
          </el-button>
        </div>
      </div>

      <el-skeleton v-if="firstLoading" :rows="6" animated />
      <el-alert
        v-else-if="loadError && !data"
        type="error"
        :closable="false"
        show-icon
        :title="loadError"
      >
        <el-button size="small" @click="manualRefresh">重试</el-button>
      </el-alert>

      <el-alert
        v-if="data && data.scope === 'sample'"
        type="warning"
        :closable="false"
        show-icon
        class="scope-hint"
        :title="`该市场暂无全市场实时快照，以下统计来自本地字典中的 ${data.sample_size} 个主力品种，只反映样本情绪`"
      />
      <el-alert
        v-if="issues.length"
        type="info"
        :closable="false"
        show-icon
        class="scope-hint"
        title="部分区块本次未取到数据"
      >
        <span>{{ issues.join('；') }}</span>
      </el-alert>

      <div v-if="data" class="module-subhead">
        <div>
          <span class="section-title">涨跌广度</span>
          <span class="muted">全市场或样本内标的的涨跌结构</span>
        </div>
        <el-button v-if="props.market === 'a_share'" link type="primary" @click="openBreadth">
          查看涨跌详情<el-icon><ArrowRight /></el-icon>
        </el-button>
      </div>
      <div v-if="data" class="metric-grid">
        <MetricCard
          label="上涨占比"
          :value="breadth ? `${fmt(breadth.up_ratio)}%` : '--'"
          hint="上涨家数 / 统计总数"
          primary
        />
        <MetricCard label="上涨家数" :value="breadth?.up ?? 0" unit="家" tone="up" />
        <MetricCard label="下跌家数" :value="breadth?.down ?? 0" unit="家" tone="down" />
        <MetricCard label="平盘家数" :value="breadth?.flat ?? 0" unit="家" />
        <MetricCard
          label="涨停家数"
          :value="breadth?.limit_up ?? 0"
          unit="家"
          tone="up"
          :hint="`判定阈值 ±${data?.threshold ?? 0}%`"
        />
        <MetricCard label="跌停家数" :value="breadth?.limit_down ?? 0" unit="家" tone="down" />
        <MetricCard
          v-if="props.market === 'a_share'"
          label="市场活跃度"
          :value="breadth?.activity_ratio != null ? `${fmt(breadth.activity_ratio)}%` : '--'"
          tone="accent"
          hint="交易所全市场活跃度"
        />
        <MetricCard
          v-else
          label="平均涨跌幅"
          :value="pct(breadth?.avg_change_pct)"
          :tone="tone(breadth?.avg_change_pct)"
          hint="样本内标的的算术平均"
        />
      </div>

      <div v-if="data" class="distribution">
        <div class="dist-head">
          <span class="section-title">涨跌分布</span>
          <span class="muted">
            统计总数 {{ breadth?.total ?? 0 }} · 平均涨跌幅 {{ pct(breadth?.avg_change_pct) }}
          </span>
        </div>
        <div class="dist-bar">
          <div class="seg up" :style="{ width: `${distribution.up}%` }" />
          <div class="seg flat" :style="{ width: `${distribution.flat}%` }" />
          <div class="seg down" :style="{ width: `${distribution.down}%` }" />
        </div>
        <div class="dist-legend">
          <span class="up">上涨 {{ breadth?.up ?? 0 }}（{{ fmt(distribution.up, 1) }}%）</span>
          <span>平盘 {{ breadth?.flat ?? 0 }}（{{ fmt(distribution.flat, 1) }}%）</span>
          <span class="down">下跌 {{ breadth?.down ?? 0 }}（{{ fmt(distribution.down, 1) }}%）</span>
        </div>
      </div>
    </el-card>

    <el-card v-if="data" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">
            资金情况
            <el-tag v-if="capital?.net_inflow_source" size="small" effect="plain" type="info">
              {{ capital.net_inflow_source }}
            </el-tag>
          </span>
          <span class="head-right">
            <span class="muted">单位：{{ capitalUnit }}</span>
            <el-button v-if="props.market === 'a_share'" link type="primary" @click="openFundFlow">
              资金流详情<el-icon><ArrowRight /></el-icon>
            </el-button>
          </span>
        </div>
      </template>
      <div class="metric-grid">
        <MetricCard label="成交额" :value="money(capital?.amount)" tone="accent" />
        <MetricCard
          label="主力净流入"
          :value="money(capital?.net_inflow)"
          :tone="tone(capital?.net_inflow)"
          :hint="capital?.net_inflow_pct != null ? `净占比 ${pct(capital.net_inflow_pct)}` : (capital?.net_inflow_note || '暂无可用的资金口径')"
        />
        <MetricCard
          label="统计标的数"
          :value="data?.sample_size ?? 0"
          unit="个"
          :hint="data?.scope === 'market' ? '全市场口径' : '本地字典采样口径'"
        />
        <MetricCard
          label="领涨榜成交额"
          :value="money((data?.top_gainers ?? []).reduce((sum, item) => sum + item.amount, 0))"
          hint="领涨榜内标的的成交额合计"
        />
      </div>

      <el-table
        v-if="props.market !== 'a_share'"
        :data="capital?.amount_top ?? []"
        size="small"
        style="margin-top: 12px"
        @row-click="(row: any) => openStock(row)"
      >
        <el-table-column type="index" label="#" width="48" align="center" />
        <el-table-column label="代码" min-width="92">
          <template #default="{ row }"><span class="code-badge">{{ row.symbol }}</span></template>
        </el-table-column>
        <el-table-column prop="name" label="名称" min-width="112" show-overflow-tooltip />
        <el-table-column label="最新价" min-width="92" align="right">
          <template #default="{ row }">{{ fmt(row.price, row.price < 10 ? 4 : 2) }}</template>
        </el-table-column>
        <el-table-column label="涨跌幅" min-width="98" align="right">
          <template #default="{ row }">
            <span class="pct-badge" :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="成交量" min-width="92" align="right">
          <template #default="{ row }">{{ volume(row.volume) }}</template>
        </el-table-column>
        <el-table-column label="成交均价" min-width="92" align="right">
          <template #default="{ row }">{{ averagePrice(row) }}</template>
        </el-table-column>
        <el-table-column label="日内振幅" min-width="88" align="right">
          <template #default="{ row }">{{ amplitude(row) }}</template>
        </el-table-column>
        <el-table-column label="昨收" min-width="92" align="right">
          <template #default="{ row }">{{ fmt(row.prev_close, row.price < 10 ? 4 : 2) }}</template>
        </el-table-column>
        <el-table-column label="成交额" min-width="108" align="right">
          <template #default="{ row }">{{ money(row.amount) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="props.market !== 'a_share'" class="table-hint">
        成交均价 = 成交额 / 成交量；日内振幅 =（最高价 - 最低价）/ 昨收
      </div>
    </el-card>

    <div v-if="data" class="ranking">
      <el-card shadow="never">
        <template #header>
          <div class="card-head">
            <span class="section-title">领涨榜</span>
            <span class="muted">点击个股查看 K 线与详情</span>
          </div>
        </template>
        <el-table
          :data="data?.top_gainers ?? []"
          size="small"
          @row-click="(row: any) => openStock(row)"
        >
          <el-table-column type="index" label="#" width="56" align="center" />
          <el-table-column label="代码" width="108">
            <template #default="{ row }">
              <span class="code-badge">{{ row.symbol }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="name" label="名称" min-width="110" show-overflow-tooltip />
          <el-table-column label="涨跌幅" width="110" align="right">
            <template #default="{ row }">
              <span class="pct-badge up">{{ pct(row.change_pct) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="成交额" width="120" align="right">
            <template #default="{ row }">{{ money(row.amount) }}</template>
          </el-table-column>
          <el-table-column prop="industry" label="行业" min-width="110" show-overflow-tooltip />
        </el-table>
        <el-empty v-if="!(data?.top_gainers ?? []).length" description="暂无上涨标的进入榜单" :image-size="60" />
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="card-head">
            <span class="section-title">领跌榜</span>
            <span class="muted">点击个股查看 K 线与详情</span>
          </div>
        </template>
        <el-table
          :data="data?.top_losers ?? []"
          size="small"
          @row-click="(row: any) => openStock(row)"
        >
          <el-table-column type="index" label="#" width="56" align="center" />
          <el-table-column label="代码" width="108">
            <template #default="{ row }">
              <span class="code-badge">{{ row.symbol }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="name" label="名称" min-width="110" show-overflow-tooltip />
          <el-table-column label="涨跌幅" width="110" align="right">
            <template #default="{ row }">
              <span class="pct-badge down">{{ pct(row.change_pct) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="成交额" width="120" align="right">
            <template #default="{ row }">{{ money(row.amount) }}</template>
          </el-table-column>
          <el-table-column prop="industry" label="行业" min-width="110" show-overflow-tooltip />
        </el-table>
        <el-empty v-if="!(data?.top_losers ?? []).length" description="暂无下跌标的进入榜单" :image-size="60" />
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.sentiment-panel {
  display: flex;
  flex-direction: column;
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.sentiment-panel :deep(.el-card) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.sentiment-panel :deep(.el-tag__content) {
  font-size: var(--qp-font-caption);
}

.head,
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13px;
}

.title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}

.head-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.spin {
  margin-right: 4px;
  animation: sentiment-spin 1s linear infinite;
}

@keyframes sentiment-spin {
  to {
    transform: rotate(360deg);
  }
}

.section-title {
  font-weight: 600;
}

.muted {
  color: var(--qp-muted);
  font-size: 12px;
}

.scope-hint {
  margin-top: 10px;
  border-radius: var(--qp-radius-sm);
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
}

.module-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 14px;
}

.module-subhead > div {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}

.distribution {
  margin-top: 16px;
}

.dist-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 13px;
}

.dist-bar {
  display: flex;
  height: 12px;
  border-radius: 6px;
  overflow: hidden;
  background: var(--el-fill-color-light);
}

.dist-bar .seg {
  height: 100%;
  transition: width var(--qp-duration-base) var(--qp-ease-out);
}

.dist-bar .up {
  background: var(--qp-up);
}

.dist-bar .down {
  background: var(--qp-down);
}

.dist-bar .flat {
  background: var(--qp-muted);
}

.dist-legend {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
  margin-top: 8px;
  font-size: 12px;
  color: var(--qp-muted);
}

.ranking {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  background: var(--qp-border);
}

.table-hint {
  margin-top: 8px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}

@media (max-width: 1180px) {
  .ranking {
    grid-template-columns: 1fr;
  }
}
</style>
