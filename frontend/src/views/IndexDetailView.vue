<script setup lang="ts">
/**
 * 指数详情页：A 股行情中心的指数卡片点击后进入。
 *
 * 展示指数实时快照 + 日线历史（新浪指数日线，失败自动回落腾讯），
 * 以及成分股与权重（科创50 等中证口径指数，含近 5 / 10 日涨跌幅）。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ashareApi } from '@/api'
import DetailHeader from '@/components/DetailHeader.vue'
import IndexConstituentsPanel from '@/components/IndexConstituentsPanel.vue'
import KLineChart from '@/components/KLineChart.vue'
import MetricCard from '@/components/MetricCard.vue'
import { blockIssues, barTime, compact, dateTime, fmt, money, pct, tone } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { AshareIndexConstituents, AshareIndexDetail } from '@/types'

const route = useRoute()
const router = useRouter()
const code = computed(() => String(route.params.code ?? ''))
const data = ref<AshareIndexDetail | null>(null)
const constituents = ref<AshareIndexConstituents | null>(null)
const loading = ref(false)
const consLoading = ref(false)
const loadError = ref('')
let detailRequestId = 0
let constituentsRequestId = 0
let releasePageRefresh: (() => void) | null = null

const quote = computed(() => data.value?.quote ?? null)
const bars = computed(() => data.value?.bars ?? [])
const issues = computed(() => blockIssues(data.value?.errors))
const amplitude = computed(() => {
  const item = quote.value
  if (!item || !item.prev_close) return 0
  return ((item.high - item.low) / item.prev_close) * 100
})

async function load() {
  if (!code.value) return
  const requestId = ++detailRequestId
  loading.value = true
  try {
    const detail = await ashareApi.indexDetail(code.value, 500)
    if (requestId === detailRequestId) {
      data.value = detail
      loadError.value = ''
    }
  } catch (error) {
    if (requestId === detailRequestId) {
      loadError.value = (error as { message?: string }).message ?? '指数详情加载失败'
    }
  } finally {
    if (requestId === detailRequestId) loading.value = false
  }
}

/** 成分股单独取数：权重与区间涨跌幅要跑一次上游，不该拖慢指数快照与走势。 */
async function loadConstituents() {
  if (!code.value) return
  const requestId = ++constituentsRequestId
  consLoading.value = true
  try {
    const payload = await ashareApi.indexConstituents(code.value)
    if (requestId === constituentsRequestId) constituents.value = payload
  } catch {
    if (requestId === constituentsRequestId) constituents.value = null
  } finally {
    if (requestId === constituentsRequestId) consLoading.value = false
  }
}

function reload() {
  void load()
  void loadConstituents()
}

function toMarkets() {
  void router.push({ path: '/markets', query: { market: 'a_share' } })
}

watch(code, () => reload())
onMounted(() => {
  releasePageRefresh = registerPageRefresh(reload)
  reload()
})
onUnmounted(() => {
  releasePageRefresh?.()
  detailRequestId += 1
  constituentsRequestId += 1
})
</script>

<template>
  <div class="detail-page page-stack" v-loading="loading">
    <DetailHeader
      :title="data?.name || code"
      :subtitle="data?.symbol || code"
      tag="指数详情"
      back="/markets"
    >
      <span class="as-of">数据时间 {{ dateTime(data?.as_of) || '--' }}</span>
      <el-button @click="toMarkets">
        <el-icon><TrendCharts /></el-icon>行情中心
      </el-button>
      <el-button :loading="loading || consLoading" @click="reload">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert
      v-if="issues.length"
      type="warning"
      :closable="false"
      show-icon
      title="以下数据本次未获取到，其余区块仍正常展示"
    >
      <ul class="issue-list">
        <li v-for="[key, message] in issues" :key="key">{{ key }}：{{ message }}</li>
      </ul>
    </el-alert>

    <el-alert v-if="loadError && !data" type="error" :closable="false" show-icon :title="loadError">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>

    <el-card shadow="never">
      <template #header>
        <span class="section-title">指数快照</span>
      </template>
      <div class="metric-grid">
        <MetricCard
          label="最新价"
          :value="fmt(quote?.price)"
          :tone="tone(quote?.change_pct)"
          :hint="`涨跌额 ${fmt(quote?.change)}`"
        />
        <MetricCard label="涨跌幅" :value="pct(quote?.change_pct)" :tone="tone(quote?.change_pct)" />
        <MetricCard label="今开" :value="fmt(quote?.open)" />
        <MetricCard label="昨收" :value="fmt(quote?.prev_close)" />
        <MetricCard label="最高" :value="fmt(quote?.high)" tone="up" />
        <MetricCard label="最低" :value="fmt(quote?.low)" tone="down" />
        <MetricCard label="振幅" :value="pct(amplitude)" :hint="'（最高 - 最低）/ 昨收'" />
        <MetricCard label="成交量" :value="compact(quote?.volume)" />
        <MetricCard label="成交额" :value="money(quote?.amount)" />
      </div>
      <el-empty v-if="!quote" description="指数实时快照本次未获取到" :image-size="60" />
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">指数走势（日线）</span>
          <span class="muted">数据源 {{ data?.source ?? '--' }} · {{ bars.length }} 根 K 线</span>
        </div>
      </template>
      <KLineChart :bars="bars" :name="data?.name" height="480px" :loading="loading" />
    </el-card>

    <IndexConstituentsPanel :data="constituents" :loading="consLoading" />

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">历史数据</span>
          <span class="muted">最近 12 个交易日</span>
        </div>
      </template>
      <el-table :data="[...bars].reverse().slice(0, 12)" size="small" style="width: 100%">
        <el-table-column label="时间" width="180">
          <template #default="{ row }">{{ barTime(row.time) || '--' }}</template>
        </el-table-column>
        <el-table-column label="开盘" align="right">
          <template #default="{ row }">{{ fmt(row.open) }}</template>
        </el-table-column>
        <el-table-column label="最高" align="right">
          <template #default="{ row }">{{ fmt(row.high) }}</template>
        </el-table-column>
        <el-table-column label="最低" align="right">
          <template #default="{ row }">{{ fmt(row.low) }}</template>
        </el-table-column>
        <el-table-column label="收盘" align="right">
          <template #default="{ row }">{{ fmt(row.close) }}</template>
        </el-table-column>
        <el-table-column label="成交量" align="right">
          <template #default="{ row }">{{ compact(row.volume) }}</template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!bars.length" description="指数历史行情本次未获取到" :image-size="60" />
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

.muted,
.as-of {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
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
</style>
