<script setup lang="ts">
/**
 * A 股市场结构（指数 / 板块 / 涨停股池）。
 *
 * 作为「行情中心」A 股页签下的一个区块渲染，不再单独占用一个导航入口。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ashareApi } from '@/api'
import { blockIssues, clockText, dateTime } from '@/utils/format'
import { markRefreshed, registerRefresh } from '@/utils/refreshScheduler'
import type { AshareOverview } from '@/types'

const router = useRouter()
const data = ref<AshareOverview | null>(null)
const loading = ref(false)
const loadError = ref('')
const sectorTab = ref<'flow' | 'industry' | 'concept'>('flow')
const REFRESH_KEY = 'ashare:overview'
let stopRefresh: (() => void) | null = null
let lastIssueSignature = ''

/** 只有首屏还没数据时才盖遮罩，后续刷新不遮住已经看到的内容。 */
const firstLoading = computed(() => loading.value && !data.value)

/** 区块 key -> 中文名，用于失败提示，避免直接暴露内部字段名。 */
const BLOCK_LABELS: Record<string, string> = {
  indices: '指数行情',
  limit_up: '涨停股池',
  limit_down: '跌停股池',
  activity: '市场活跃度',
  fund_flow: '资金详情',
  sector_flow: '板块资金流',
  industry: '行业板块',
  concept: '概念板块',
  offline: '离线演示模式',
}

const issues = computed(() =>
  blockIssues(data.value?.errors).map(([key, message]) => ({
    key,
    label: BLOCK_LABELS[key] ?? key,
    message,
  })),
)

/** 本次真正降级过的区块（东财不可达时自动切到同花顺）。 */
const fallbackSources = computed(() => {
  const sources = new Set<string>()
  const fundSource = data.value?.fund_flow?.source
  if (fundSource) sources.add(fundSource)
  const sectorSource = data.value?.sectors?.flow?.[0]?.source
  if (sectorSource) sources.add(sectorSource)
  return [...sources].filter((source) => !source.startsWith('东方财富'))
})

function fmt(value: number | undefined | null, digits = 2): string {
  if (value === undefined || value === null) return '--'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function pct(value: number | undefined | null): string {
  if (value === undefined || value === null) return '--'
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`
}

function money(value: number | undefined | null): string {
  if (value === undefined || value === null) return '--'
  if (Math.abs(value) >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (Math.abs(value) >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

function tone(value: number | undefined | null): 'up' | 'down' | 'default' {
  const num = value ?? 0
  if (num > 0) return 'up'
  if (num < 0) return 'down'
  return 'default'
}

/** ---------------- 卡片下钻：每个卡片都可以点进对应的详情页 ---------------- */

function openIndex(code: string) {
  if (!code) return
  void router.push({ path: `/detail/index/${code}` })
}

function openBreadth(tab?: 'limit_up' | 'limit_down') {
  void router.push({ path: '/detail/breadth', query: tab ? { tab } : {} })
}

function openSector(row: { code?: string; name?: string }) {
  const name = String(row?.name ?? '')
  if (!name) return
  void router.push({ path: '/detail/sector', query: { code: row?.code ?? '', name } })
}

function openStock(symbol: string, name = '') {
  if (!symbol) return
  void router.push({ path: `/detail/stock/${symbol}`, query: { market: 'a_share', name } })
}

async function load(manual = false) {
  if (loading.value) return
  loading.value = true
  try {
    data.value = await ashareApi.overview({ limit_up_limit: 80, sector_limit: 40 })
    loadError.value = ''
    const list = issues.value
    const signature = list.map((item) => item.key).sort().join(',')
    if (list.length && (manual || signature !== lastIssueSignature)) {
      ElMessage.warning(`部分区块本次未取到数据：${list.map((item) => item.label).join('、')}`)
    }
    lastIssueSignature = signature
  } catch (err) {
    loadError.value = (err as { message?: string }).message ?? 'A 股市场全景加载失败'
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

async function manualRefresh() {
  await load(true)
  markRefreshed(REFRESH_KEY)
}

onMounted(async () => {
  await load()
  stopRefresh = registerRefresh(REFRESH_KEY, () => load(), { intervalMs: 60_000 })
})

onUnmounted(() => {
  stopRefresh?.()
})
</script>

<template>
  <div
    class="ashare-panel"
    v-loading="firstLoading"
    element-loading-text="正在获取 A 股全景（首次取数较慢）…"
  >
    <el-card shadow="never">
      <div class="head">
        <div class="title">
          <el-tag size="small" effect="plain" type="info">数据时间 {{ dateTime(data?.as_of) || '--' }}</el-tag>
          <el-tag v-if="fallbackSources.length" size="small" effect="plain" type="warning">
            已自动降级：{{ fallbackSources.join('、') }}
          </el-tag>
          <el-tag v-if="loading && data" size="small" effect="plain" type="info">
            <el-icon class="spin"><Loading /></el-icon>后台刷新中
          </el-tag>
        </div>
        <el-button :loading="loading" @click="manualRefresh">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
      </div>
      <el-skeleton v-if="firstLoading" :rows="4" animated />
      <el-alert
        v-else-if="loadError && !data"
        type="error"
        :closable="false"
        show-icon
        :title="loadError"
      >
        <el-button size="small" @click="manualRefresh">重试</el-button>
      </el-alert>
      <div v-if="data" class="section-kicker">
        <span class="section-title">核心指数</span>
        <span class="muted">点击指数进入独立行情页</span>
      </div>
      <div v-if="data" class="indices">
        <div
          v-for="item in data?.indices ?? []"
          :key="item.code"
          class="index-card clickable"
          @click="openIndex(item.code)"
        >
          <div class="index-name">
            {{ item.name }}
            <el-icon class="arrow"><ArrowRight /></el-icon>
          </div>
          <div class="index-price" :class="tone(item.change_pct)">{{ fmt(item.price) }}</div>
          <div class="index-change" :class="tone(item.change_pct)">
            {{ item.change >= 0 ? '+' : '' }}{{ fmt(item.change) }}（{{ pct(item.change_pct) }}）
          </div>
          <div class="index-meta">成交额 {{ money(item.amount) }}</div>
        </div>
        <el-empty v-if="!data?.indices?.length" description="指数数据暂不可用" :image-size="60" />
      </div>
    </el-card>

    <el-card v-if="data" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">板块详情</span>
          <span class="head-right">
            <span class="muted">点击任意板块查看成分股</span>
            <el-radio-group v-model="sectorTab" size="small">
              <el-radio-button value="flow">资金流</el-radio-button>
              <el-radio-button value="industry">行业板块</el-radio-button>
              <el-radio-button value="concept">概念板块</el-radio-button>
            </el-radio-group>
          </span>
        </div>
      </template>

      <el-table
        v-if="sectorTab === 'flow'"
        :data="data?.sectors.flow ?? []"
        size="small"
        max-height="420"
        @row-click="(row: any) => openSector(row)"
      >
        <el-table-column type="index" label="#" width="60" align="center" />
        <el-table-column prop="name" label="行业" min-width="140" />
        <el-table-column label="涨跌幅" width="110" align="right">
          <template #default="{ row }">
            <span :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净流入" width="140" align="right">
          <template #default="{ row }">
            <span :class="row.main_net >= 0 ? 'up' : 'down'">{{ money(row.main_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净占比" width="120" align="right">
          <template #default="{ row }">{{ pct(row.main_pct) }}</template>
        </el-table-column>
        <el-table-column prop="leader" label="净流入最大股" min-width="130" show-overflow-tooltip />
        <el-table-column label="数据源" width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.source ?? '--' }}</template>
        </el-table-column>
      </el-table>

      <el-table
        v-else
        :data="(sectorTab === 'industry' ? data?.sectors.industry : data?.sectors.concept) ?? []"
        size="small"
        max-height="420"
        @row-click="(row: any) => openSector(row)"
      >
        <el-table-column type="index" label="#" width="60" align="center" />
        <el-table-column prop="name" label="板块" min-width="140" />
        <el-table-column label="涨跌幅" width="110" align="right">
          <template #default="{ row }">
            <span :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="总市值/成交额" width="160" align="right">
          <template #default="{ row }">{{ money(row.amount) }}</template>
        </el-table-column>
        <el-table-column label="换手率" width="110" align="right">
          <template #default="{ row }">{{ fmt(row.turnover) }}%</template>
        </el-table-column>
        <el-table-column label="涨/跌家数" width="120" align="right">
          <template #default="{ row }">{{ row.up_count }} / {{ row.down_count }}</template>
        </el-table-column>
        <el-table-column prop="leader" label="领涨股" min-width="130" show-overflow-tooltip />
      </el-table>

      <el-empty
        v-if="!((sectorTab === 'flow' ? data?.sectors.flow : sectorTab === 'industry' ? data?.sectors.industry : data?.sectors.concept) ?? []).length"
        :description="sectorTab === 'flow' ? '板块资金流本次未获取到' : '板块行情本次未获取到'"
        :image-size="60"
      />
    </el-card>

    <el-card v-if="data" shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">涨停股池</span>
          <span class="head-right">
            <span class="muted">共 {{ data?.limit_up.count ?? 0 }} 家 · 点击个股查看详情</span>
            <el-button link type="primary" @click="openBreadth('limit_up')">
              全部<el-icon><ArrowRight /></el-icon>
            </el-button>
          </span>
        </div>
      </template>
      <el-table
        :data="data?.limit_up.items ?? []"
        size="small"
        max-height="460"
        @row-click="(row: any) => openStock(row.symbol, row.name)"
      >
        <el-table-column prop="symbol" label="代码" width="100" />
        <el-table-column prop="name" label="名称" min-width="110" show-overflow-tooltip />
        <el-table-column label="最新价" width="100" align="right">
          <template #default="{ row }">{{ fmt(row.price) }}</template>
        </el-table-column>
        <el-table-column label="涨跌幅" width="100" align="right">
          <template #default="{ row }"><span class="up">{{ pct(row.change_pct) }}</span></template>
        </el-table-column>
        <el-table-column label="封板资金" width="130" align="right">
          <template #default="{ row }">{{ money(row.seal_amount) }}</template>
        </el-table-column>
        <el-table-column prop="limit_up_days" label="连板" width="90" align="right" />
        <el-table-column prop="break_count" label="炸板次数" width="100" align="right" />
        <el-table-column label="首次封板" width="110" align="right">
          <template #default="{ row }">{{ clockText(row.first_seal_time) || '--' }}</template>
        </el-table-column>
        <el-table-column prop="industry" label="所属行业" min-width="120" show-overflow-tooltip />
      </el-table>
    </el-card>

    <el-alert
      v-if="issues.length"
      type="warning"
      :closable="false"
      show-icon
      title="以下区块本次未取到数据，其余区块仍会正常展示"
    >
      <ul class="error-list">
        <li v-for="item in issues" :key="item.key">{{ item.label }}：{{ item.message }}</li>
      </ul>
    </el-alert>
  </div>
</template>

<style scoped>
.ashare-panel {
  display: flex;
  flex-direction: column;
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.ashare-panel :deep(.el-card) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.head,
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
}

.section-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
}

.muted {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.indices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-border);
  margin-top: 12px;
}

.section-kicker {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-top: 14px;
}

.section-kicker .section-title {
  margin-bottom: 0;
}

.index-card {
  padding: 12px 14px;
  border: 0;
  border-radius: 0;
  background: var(--qp-panel-2);
}

/* 每个卡片都可以点进详情页，统一给出可点击反馈 */
.clickable {
  cursor: pointer;
  transition:
    border-color var(--qp-duration-fast) var(--qp-ease-out),
    box-shadow var(--qp-duration-fast) var(--qp-ease-out),
    transform var(--qp-duration-fast) var(--qp-ease-out);
}

.clickable:hover {
  background: var(--qp-accent-bg);
}

.head-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.spin {
  margin-right: 4px;
  animation: ashare-spin 1s linear infinite;
}

@keyframes ashare-spin {
  to {
    transform: rotate(360deg);
  }
}

.arrow {
  font-size: 11px;
  color: var(--qp-muted-2);
}

:deep(.el-table__row) {
  cursor: pointer;
}

.index-name {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12px;
  color: var(--qp-muted);
}

.index-price {
  font-size: 22px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  margin: 4px 0 2px;
}

.index-change {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.index-meta {
  margin-top: 6px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
}

.flow-hint {
  margin-top: 12px;
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}

.error-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
}
</style>
