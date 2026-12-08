<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useWatchlistStore } from '@/stores/watchlist'
import { useSyncStore } from '@/stores/sync'
import { useRealtimeStore } from '@/stores/realtime'
import { marketApi } from '@/api'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { dateTime } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { markRefreshed, registerRefresh } from '@/utils/refreshScheduler'
import type { MarketKey, SymbolInfo, WatchQuote } from '@/types'

const router = useRouter()
const store = useWatchlistStore()
const sync = useSyncStore()
const realtime = useRealtimeStore()

const addMarket = ref<MarketKey>('a_share')
const addSymbol = ref('')
const addName = ref('')
const candidate = ref<SymbolInfo[]>([])
const adding = ref(false)
const REFRESH_KEY = 'watchlist:quotes'
let stopRefresh: (() => void) | null = null
let releasePageRefresh: (() => void) | null = null
let realtimeUnsubscribers: Array<() => void> = []

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
  { label: '外汇', value: 'forex' },
]

const sections = computed(() =>
  store.sections
    .map((section) => ({
      ...section,
      rows: section.rows.map((row) => ({
        ...row,
        quote: realtime.quoteFor(row.market, row.symbol) ?? row.quote,
      })),
    }))
    .filter((item) => item.rows.length),
)

function fmt(value: number | undefined, digits = 2): string {
  if (value === undefined || value === null) return '--'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function amount(value: number | undefined): string {
  const num = value ?? 0
  if (!num) return '--'
  if (Math.abs(num) >= 1e8) return `${(num / 1e8).toFixed(2)} 亿`
  if (Math.abs(num) >= 1e4) return `${(num / 1e4).toFixed(2)} 万`
  return num.toFixed(0)
}

function pct(value: number | undefined): string {
  if (value === undefined || value === null) return '--'
  return `${value >= 0 ? '+' : ''}${fmt(value)}%`
}

function quoteSort(key: keyof WatchQuote) {
  return (left: { quote?: WatchQuote | null }, right: { quote?: WatchQuote | null }) => {
    const leftValue = Number(left.quote?.[key] ?? 0)
    const rightValue = Number(right.quote?.[key] ?? 0)
    return leftValue - rightValue
  }
}

async function loadCandidates() {
  candidate.value = await marketApi.searchSymbols('', addMarket.value, 60)
}

function onSelect(item: SymbolInfo) {
  addSymbol.value = item.symbol
  addName.value = item.name
}

async function add() {
  const symbol = addSymbol.value.trim()
  if (!symbol) {
    ElMessage.warning('请先选择要加入自选的标的')
    return
  }
  adding.value = true
  try {
    await store.add({ market: addMarket.value, symbol, name: addName.value })
    markRefreshed(REFRESH_KEY)
    ElMessage.success(`已加入自选：${symbol}`)
    addSymbol.value = ''
    addName.value = ''
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '加入自选失败')
  } finally {
    adding.value = false
  }
}

async function remove(symbol: string, market: MarketKey, name: string) {
  try {
    await ElMessageBox.confirm(`将 ${name || symbol} 移出自选？`, '移出自选', { type: 'warning' })
  } catch {
    return
  }
  await store.remove(market, symbol)
  markRefreshed(REFRESH_KEY)
  ElMessage.success('已移出自选')
}

function openDetail(market: MarketKey, symbol: string, name: string) {
  void router.push({ path: `/detail/stock/${symbol}`, query: { market, name } })
}

async function reloadAll() {
  await store.reload()
  markRefreshed(REFRESH_KEY)
}

function syncRealtimeSubscriptions() {
  realtimeUnsubscribers.forEach((unsubscribe) => unsubscribe())
  realtimeUnsubscribers = []
  for (const group of store.groups) {
    for (const item of group.items) {
      realtimeUnsubscribers.push(realtime.subscribe(item.market, item.symbol))
    }
  }
}

watch(
  () =>
    store.groups
      .flatMap((group) => group.items.map((item) => `${group.market}:${item.symbol}`))
      .sort()
      .join('|'),
  syncRealtimeSubscriptions,
)

onMounted(async () => {
  await Promise.all([store.reload(), sync.load(), loadCandidates()])
  releasePageRefresh = registerPageRefresh(reloadAll)
  stopRefresh = registerRefresh(
    REFRESH_KEY,
    async () => {
      if (realtime.status !== 'open') await store.refreshQuotes()
    },
    { intervalMs: 30_000 },
  )
})

onUnmounted(() => {
  releasePageRefresh?.()
  stopRefresh?.()
  realtimeUnsubscribers.forEach((unsubscribe) => unsubscribe())
})
</script>

<template>
  <div class="watchlist page-stack">
    <section class="watchlist-toolbar">
      <div class="summary">
        <el-tag size="small" effect="plain">{{ store.total }} 个品种</el-tag>
        <el-tag v-if="sync.status" size="small" effect="plain" type="info">
          最近同步 {{ dateTime(sync.status.last_finished) || '尚未同步' }}
        </el-tag>
        <el-tag size="small" effect="plain" :type="realtime.status === 'open' ? 'success' : 'info'">
          {{ realtime.status === 'open' ? '实时行情已连接' : '实时行情重连中' }}
        </el-tag>
      </div>
      <div class="actions">
        <el-select v-model="addMarket" style="width: 110px" @change="loadCandidates">
          <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <SymbolSearch
          :market="addMarket"
          :symbols="candidate"
          :model-value="addSymbol"
          @update:model-value="(value: string) => (addSymbol = value)"
          @select="onSelect"
        />
        <el-button type="primary" :loading="adding" @click="add">
          <el-icon><Plus /></el-icon>加入自选
        </el-button>
        <el-button :loading="store.loading" @click="reloadAll">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </section>

    <el-empty
      v-if="!sections.length"
      description="还没有自选品种，在上方搜索代码或名称后加入"
      :image-size="90"
    />

    <div v-if="sections.length" class="surface-group watch-groups">
      <el-card v-for="section in sections" :key="section.market" shadow="never">
        <template #header>
          <div class="section-head">
            <span class="section-title">{{ section.label }}</span>
            <span class="muted">{{ section.rows.length }} 个 · 更新于 {{ store.updatedAt || '--' }}</span>
          </div>
        </template>
        <el-table :data="section.rows" size="small" style="width: 100%">
        <el-table-column prop="symbol" label="代码" width="110" />
        <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <el-link type="primary" @click="openDetail(section.market, row.symbol, row.name)">
              {{ row.name || row.quote?.name || row.symbol }}
            </el-link>
          </template>
        </el-table-column>
        <el-table-column label="最新价" width="110" align="right" sortable :sort-method="quoteSort('price')">
          <template #default="{ row }">{{ fmt(row.quote?.price, (row.quote?.price ?? 0) < 10 ? 4 : 2) }}</template>
        </el-table-column>
        <el-table-column label="涨跌" width="100" align="right">
          <template #default="{ row }">
            <span :class="(row.quote?.change ?? 0) >= 0 ? 'up' : 'down'">{{ fmt(row.quote?.change) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="涨跌幅" width="100" align="right" sortable :sort-method="quoteSort('change_pct')">
          <template #default="{ row }">
            <span :class="(row.quote?.change_pct ?? 0) >= 0 ? 'up' : 'down'">
              {{ pct(row.quote?.change_pct) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="成交额" width="120" align="right" sortable :sort-method="quoteSort('amount')">
          <template #default="{ row }">{{ amount(row.quote?.amount) }}</template>
        </el-table-column>
        <el-table-column label="数据源" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="muted">{{ row.quote?.source || '--' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" align="center">
          <template #default="{ row }">
            <el-button link type="danger" size="small" @click="remove(row.symbol, section.market, row.name)">
              移除
            </el-button>
          </template>
        </el-table-column>
        </el-table>
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.watchlist {
  display: flex;
}

.watchlist-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 0;
  border-bottom: 1px solid var(--qp-border);
}

.summary {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.section-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.section-title {
  font-size: 13px;
  font-weight: 600;
}

.muted {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
