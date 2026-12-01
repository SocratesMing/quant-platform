<script setup lang="ts">
/**
 * A 股市场结构（板块 / 涨停股池）。
 *
 * 核心指数已拆到首屏的 `CoreIndexPanel`；两者通过 `useAshareOverview`
 * 共享同一份 `/ashare/overview` 数据与 60 秒刷新任务。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { blockIssues, clockText, dateTime } from '@/utils/format'
import { useAshareOverview } from '@/utils/useAshareOverview'

/** `refreshSignal` 由行情中心工具栏的「刷新」按钮递增，避免整块重建。 */
const props = withDefaults(defineProps<{ refreshSignal?: number }>(), { refreshSignal: 0 })

const router = useRouter()
const {
  data,
  loading,
  error: loadError,
  firstLoading,
  ensure,
  manualRefresh,
  acquire,
  release,
} = useAshareOverview()
const sectorTab = ref<'flow' | 'industry' | 'concept'>('flow')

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

/** ---------------- 卡片下钻：每个卡片都可以点进对应的详情页 ---------------- */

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

onMounted(async () => {
  acquire()
  // 与核心指数共享同一份缓存：命中就先用旧数据渲染，过期才在后台刷新。
  await ensure()
})

watch(
  () => props.refreshSignal,
  () => void manualRefresh(),
)

onUnmounted(release)
</script>

<template>
  <div
    class="ashare-panel"
    v-loading="firstLoading"
    element-loading-text="正在获取 A 股全景（首次取数较慢）…"
  >
    <div class="panel-toolbar">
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
    <el-empty v-else-if="!data" description="A 股结构暂无数据" :image-size="60" />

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
        @row-click="(row: any) => openSector(row)"
      >
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column prop="name" label="行业" min-width="130" />
        <el-table-column label="涨跌幅" min-width="104" align="right">
          <template #default="{ row }">
            <span class="pct-badge" :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净流入" min-width="120" align="right">
          <template #default="{ row }">
            <span class="data-value" :class="row.main_net >= 0 ? 'up' : 'down'">{{ money(row.main_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净占比" min-width="104" align="right">
          <template #default="{ row }">{{ pct(row.main_pct) }}</template>
        </el-table-column>
        <el-table-column prop="leader" label="净流入最大股" min-width="120" show-overflow-tooltip />
        <el-table-column label="数据源" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.source ?? '--' }}</template>
        </el-table-column>
      </el-table>

      <el-table
        v-else
        :data="(sectorTab === 'industry' ? data?.sectors.industry : data?.sectors.concept) ?? []"
        size="small"
        @row-click="(row: any) => openSector(row)"
      >
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column prop="name" label="板块" min-width="130" />
        <el-table-column label="涨跌幅" min-width="104" align="right">
          <template #default="{ row }">
            <span class="pct-badge" :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="总市值/成交额" min-width="130" align="right">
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
        @row-click="(row: any) => openStock(row.symbol, row.name)"
      >
        <el-table-column prop="symbol" label="代码" min-width="88" />
        <el-table-column prop="name" label="名称" min-width="108" show-overflow-tooltip />
        <el-table-column label="最新价" min-width="88" align="right">
          <template #default="{ row }">{{ fmt(row.price) }}</template>
        </el-table-column>
        <el-table-column label="涨跌幅" min-width="96" align="right">
          <template #default="{ row }"><span class="pct-badge up">{{ pct(row.change_pct) }}</span></template>
        </el-table-column>
        <el-table-column label="封板资金" min-width="108" align="right">
          <template #default="{ row }">{{ money(row.seal_amount) }}</template>
        </el-table-column>
        <el-table-column prop="limit_up_days" label="连板" min-width="76" align="right" />
        <el-table-column prop="break_count" label="炸板次数" min-width="84" align="right" />
        <el-table-column label="首次封板" min-width="92" align="right">
          <template #default="{ row }">{{ clockText(row.first_seal_time) || '--' }}</template>
        </el-table-column>
        <el-table-column prop="industry" label="所属行业" min-width="112" show-overflow-tooltip />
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

.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: var(--qp-panel);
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
