<script setup lang="ts">
/**
 * 涨跌分布详情页：行情中心「涨跌与涨停统计」卡片点击后进入。
 *
 * 市场活跃度 + 涨停 / 跌停股池完整列表，个股行可直接下钻到个股详情页。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ashareApi } from '@/api'
import DetailHeader from '@/components/DetailHeader.vue'
import MetricCard from '@/components/MetricCard.vue'
import { blockIssues, clockText, dateTime, fmt, money, pct } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { AshareBreadth } from '@/types'

const route = useRoute()
const router = useRouter()
const data = ref<AshareBreadth | null>(null)
const loading = ref(false)
const loadError = ref('')
const tab = ref<'limit_up' | 'limit_down'>('limit_up')
const keyword = ref('')
let releasePageRefresh: (() => void) | null = null

const activity = computed(() => {
  const raw = data.value?.activity ?? {}
  const pick = (key: string): number => {
    const value = raw[key] ?? raw[`${key}:`]
    return Number(String(value ?? '0').replace('%', '')) || 0
  }
  return {
    up: pick('上涨'),
    down: pick('下跌'),
    flat: pick('平盘'),
    limitUp: pick('涨停'),
    limitDown: pick('跌停'),
    real: pick('真实涨跌幅'),
    activity: pick('活跃度'),
  }
})

const pool = computed(() =>
  tab.value === 'limit_up' ? (data.value?.limit_up ?? { count: 0, items: [] }) : (data.value?.limit_down ?? { count: 0, items: [] }),
)

const rows = computed(() => {
  const text = keyword.value.trim().toUpperCase()
  if (!text) return pool.value.items
  return pool.value.items.filter(
    (item) => item.symbol.toUpperCase().includes(text) || item.name.toUpperCase().includes(text),
  )
})

const issues = computed(() => blockIssues(data.value?.errors))

async function load() {
  loading.value = true
  try {
    data.value = await ashareApi.breadth(300)
    loadError.value = ''
  } catch (error) {
    loadError.value = (error as { message?: string }).message ?? '涨跌分布加载失败'
  } finally {
    loading.value = false
  }
}

function openStock(symbol: string, name: string) {
  void router.push({ path: `/detail/stock/${symbol}`, query: { market: 'a_share', name } })
}

onMounted(() => {
  releasePageRefresh = registerPageRefresh(load)
  const queryTab = String(route.query.tab ?? '')
  if (queryTab === 'limit_down' || queryTab === 'limit_up') tab.value = queryTab
  void load()
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="detail-page page-stack" v-loading="loading">
    <DetailHeader title="市场广度" :subtitle="`数据时间 ${dateTime(data?.as_of) || '--'}`" tag="A 股" back="/markets">
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert
      v-if="issues.length"
      type="warning"
      :closable="false"
      show-icon
      title="以下区块本次未取到数据，其余区块仍正常展示"
    >
      <ul class="issue-list">
        <li v-for="[key, message] in issues" :key="key">{{ key }}：{{ message }}</li>
      </ul>
    </el-alert>

    <el-alert v-if="loadError && !data" type="error" :closable="false" show-icon :title="loadError">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>

    <el-card shadow="never">
      <template #header><span class="section-title">市场活跃度</span></template>
      <div class="metric-grid">
        <MetricCard label="涨停家数" :value="data?.limit_up.count ?? activity.limitUp" unit="家" tone="up" />
        <MetricCard label="跌停家数" :value="data?.limit_down.count ?? activity.limitDown" unit="家" tone="down" />
        <MetricCard label="上涨家数" :value="activity.up" unit="家" tone="up" />
        <MetricCard label="下跌家数" :value="activity.down" unit="家" tone="down" />
        <MetricCard label="平盘家数" :value="activity.flat" unit="家" />
        <MetricCard label="真实涨跌幅" :value="pct(activity.real)" hint="交易所口径真实涨跌" />
        <MetricCard label="市场活跃度" :value="activity.activity ? `${activity.activity}%` : '--'" tone="accent" />
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <el-radio-group v-model="tab" size="small">
            <el-radio-button value="limit_up">涨停股池（{{ data?.limit_up.count ?? 0 }}）</el-radio-button>
            <el-radio-button value="limit_down">跌停股池（{{ data?.limit_down.count ?? 0 }}）</el-radio-button>
          </el-radio-group>
          <el-input v-model="keyword" placeholder="筛选代码 / 名称" clearable size="small" style="width: 200px" />
        </div>
      </template>
      <el-table
        :data="rows"
        size="small"
        style="width: 100%"
        @row-click="(row: any) => openStock(row.symbol, row.name)"
      >
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column prop="symbol" label="代码" min-width="88" />
        <el-table-column prop="name" label="名称" min-width="108" show-overflow-tooltip />
        <el-table-column label="最新价" min-width="88" align="right">
          <template #default="{ row }">{{ fmt(row.price) }}</template>
        </el-table-column>
        <el-table-column label="涨跌幅" min-width="96" align="right">
          <template #default="{ row }">
            <span class="pct-badge" :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="成交额" min-width="104" align="right">
          <template #default="{ row }">{{ money(row.amount) }}</template>
        </el-table-column>
        <el-table-column label="换手率" min-width="86" align="right">
          <template #default="{ row }">{{ fmt(row.turnover_rate) }}%</template>
        </el-table-column>
        <el-table-column label="封板资金" min-width="104" align="right">
          <template #default="{ row }">{{ money(row.seal_amount) }}</template>
        </el-table-column>
        <el-table-column label="首次封板" min-width="92" align="right">
          <template #default="{ row }">{{ clockText(row.first_seal_time) || '--' }}</template>
        </el-table-column>
        <el-table-column prop="limit_up_days" label="连板" min-width="76" align="right" />
        <el-table-column prop="industry" label="所属行业" min-width="112" show-overflow-tooltip />
      </el-table>
      <el-empty v-if="!rows.length" :description="tab === 'limit_up' ? '涨停股池本次未获取到' : '跌停股池本次未获取到'" :image-size="60" />
    </el-card>
  </div>
</template>

<style scoped>
.detail-page {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

.section-title {
  font-size: 14px;
  font-weight: 600;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.issue-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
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
</style>
