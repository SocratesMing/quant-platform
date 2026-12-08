<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { marketApi } from '@/api'
import DetailHeader from '@/components/DetailHeader.vue'
import KLineChart from '@/components/KLineChart.vue'
import { barTime, dateTime } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import { bpsText, yieldHistorySummary } from '@/utils/bondYields'
import type { BondYieldHistory, KlineBar } from '@/types'

type Region = 'cn' | 'us'

const SUPPORTED_TENORS = new Set([1, 2, 3, 5, 7, 10, 20, 30])
const route = useRoute()
const router = useRouter()
const tenor = computed(() => Number(route.params.tenor ?? 0))
const label = computed(() => `${tenor.value}Y`)
const region = ref<Region>('cn')
const windowSize = ref(1000)
const histories = ref<Record<Region, BondYieldHistory | null>>({ cn: null, us: null })
const loading = ref(false)
const loadError = ref('')
let requestId = 0
let releasePageRefresh: (() => void) | null = null

const selected = computed(() => histories.value[region.value])
const bars = computed<KlineBar[]>(() => selected.value?.bars ?? [])
const visibleBars = computed(() => bars.value.slice(-windowSize.value))
const summary = computed(() => yieldHistorySummary(visibleBars.value))
const fullSummary = computed(() => yieldHistorySummary(bars.value))
const sourceText = computed(() => selected.value?.source ?? '--')
const asOf = computed(() => selected.value?.as_of || summary.value.asOf || '--')
const dayChange = computed(() => {
  const current = bars.value.at(-1)?.close
  const previous = bars.value.at(-2)?.close
  if (current === undefined || previous === undefined) return null
  return Number(((current - previous) * 100).toFixed(2))
})
const availableRegions = computed(() =>
  (['cn', 'us'] as Region[]).filter((item) => (histories.value[item]?.bars.length ?? 0) > 0),
)

function setRegion(next: string | number | boolean | undefined) {
  const value = String(next)
  if (value === 'cn' || value === 'us') region.value = value
}

async function load() {
  if (!SUPPORTED_TENORS.has(tenor.value)) {
    loadError.value = `不支持的国债期限：${tenor.value || '--'}`
    return
  }
  const currentRequest = ++requestId
  loading.value = true
  loadError.value = ''
  const [china, us] = await Promise.allSettled([
    marketApi.bondYieldHistory('cn', tenor.value, 1000),
    marketApi.bondYieldHistory('us', tenor.value, 1000),
  ])
  if (currentRequest !== requestId) return
  histories.value = {
    cn: china.status === 'fulfilled' ? china.value : null,
    us: us.status === 'fulfilled' ? us.value : null,
  }
  const failures = [
    china.status === 'rejected' ? `中国：${String(china.reason?.message ?? china.reason)}` : '',
    us.status === 'rejected' ? `美国：${String(us.reason?.message ?? us.reason)}` : '',
  ].filter(Boolean)
  if (failures.length) loadError.value = failures.join('；')
  if (!histories.value[region.value]?.bars.length && availableRegions.value.length) {
    region.value = availableRegions.value[0]
  }
  loading.value = false
}

function backToBonds() {
  void router.push({ path: '/markets', query: { market: 'bonds' } })
}

function tone(value: number | null | undefined): 'up' | 'down' | 'flat' {
  if (!value) return 'flat'
  return value > 0 ? 'up' : 'down'
}

function yieldText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '--'
  return `${value.toFixed(2)}%`
}

watch(
  () => route.params.tenor,
  () => {
    histories.value = { cn: null, us: null }
    void load()
  },
)

onMounted(() => {
  releasePageRefresh = registerPageRefresh(load)
  void load()
})
onUnmounted(() => {
  releasePageRefresh?.()
  requestId += 1
})
</script>

<template>
  <div class="detail-page page-stack" v-loading="loading">
    <DetailHeader
      :title="`${label} 国债收益率 K线`"
      subtitle="中国 / 美国"
      tag="债券详情"
      back="/markets"
    >
      <span class="as-of">数据日期 {{ dateTime(asOf) || asOf || '--' }}</span>
      <el-button @click="backToBonds">
        <el-icon><TrendCharts /></el-icon>债券行情
      </el-button>
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert
      v-if="loadError"
      type="warning"
      :closable="false"
      show-icon
      :title="loadError"
    />

    <div class="history-toolbar">
      <el-radio-group
        :model-value="region"
        size="small"
        aria-label="国债市场"
        @update:model-value="setRegion"
      >
        <el-radio-button value="cn">中国国债</el-radio-button>
        <el-radio-button value="us">美国国债</el-radio-button>
      </el-radio-group>
      <div class="window-switch" role="group" aria-label="历史区间">
        <button
          v-for="option in [
            { label: '3月', value: 63 },
            { label: '6月', value: 126 },
            { label: '1年', value: 250 },
            { label: '3年', value: 750 },
            { label: '全部', value: 1000 },
          ]"
          :key="option.value"
          type="button"
          :class="{ active: windowSize === option.value }"
          @click="windowSize = option.value"
        >
          {{ option.label }}
        </button>
      </div>
    </div>

    <div class="history-tape" aria-label="国债收益率摘要">
      <div class="tape-item">
        <span>最新收益率</span>
        <strong>{{ yieldText(summary.latest) }}</strong>
        <small :class="`tone-${tone(dayChange)}`">{{ bpsText(dayChange) }}</small>
      </div>
      <div class="tape-item">
        <span>所选区间变动</span>
        <strong>{{ bpsText(summary.periodChangeBps) }}</strong>
        <small>{{ summary.asOf || '--' }}</small>
      </div>
      <div class="tape-item">
        <span>区间最高</span>
        <strong>{{ yieldText(summary.rangeHigh) }}</strong>
        <small>日K最高收益率</small>
      </div>
      <div class="tape-item">
        <span>区间最低</span>
        <strong>{{ yieldText(summary.rangeLow) }}</strong>
        <small>日K最低收益率</small>
      </div>
    </div>

    <section class="chart-shell">
      <div class="chart-heading">
        <div>
          <h2>{{ selected?.name || `${region === 'cn' ? '中国' : '美国'}${label}国债` }}</h2>
          <p>开盘、最高、最低、收盘均为对应期限国债收益率（%）</p>
        </div>
        <div class="chart-meta">
          <span>日K</span>
          <span>{{ visibleBars.length }} 根</span>
          <span>来源 {{ sourceText }}</span>
        </div>
      </div>
      <KLineChart
        v-if="visibleBars.length"
        :bars="visibleBars"
        :name="selected?.name"
        height="500px"
        :loading="loading"
        :volume-enabled="false"
        :persist-key="`bond.${region}.${tenor}`"
      />
      <el-empty
        v-else
        :description="loadError || '该期限国债收益率历史数据暂不可用'"
        :image-size="72"
      />
    </section>

    <section class="history-table">
      <div class="table-heading">
        <h2>最近交易日</h2>
        <span>全量区间最高 {{ yieldText(fullSummary.rangeHigh) }} · 最低 {{ yieldText(fullSummary.rangeLow) }}</span>
      </div>
      <el-table :data="[...bars].reverse().slice(0, 15)" size="small">
        <el-table-column label="日期" min-width="110">
          <template #default="{ row }">{{ barTime(row.time) }}</template>
        </el-table-column>
        <el-table-column label="开盘" align="right">
          <template #default="{ row }">{{ yieldText(row.open) }}</template>
        </el-table-column>
        <el-table-column label="最高" align="right">
          <template #default="{ row }">{{ yieldText(row.high) }}</template>
        </el-table-column>
        <el-table-column label="最低" align="right">
          <template #default="{ row }">{{ yieldText(row.low) }}</template>
        </el-table-column>
        <el-table-column label="收盘" align="right">
          <template #default="{ row }">{{ yieldText(row.close) }}</template>
        </el-table-column>
      </el-table>
    </section>

    <p class="source-note">
      数据来源：{{ sourceText }}。收益率 K 线用于观察期限收益率的日间波动，不代表债券价格行情。
    </p>
  </div>
</template>

<style scoped>
.detail-page {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

.as-of {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.history-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.window-switch {
  display: flex;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.window-switch button {
  min-width: 56px;
  height: 30px;
  padding: 0 10px;
  border: 0;
  border-left: 1px solid var(--qp-border);
  background: transparent;
  color: var(--qp-muted);
  font: inherit;
  font-size: var(--qp-font-caption);
  cursor: pointer;
}

.window-switch button:first-child {
  border-left: 0;
}

.window-switch button:hover,
.window-switch button:focus-visible {
  color: var(--qp-text);
  background: var(--qp-panel-2);
}

.window-switch button.active {
  color: var(--qp-accent-text);
  background: var(--qp-accent-bg);
  font-weight: 600;
}

.history-tape {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.tape-item {
  display: grid;
  gap: 3px;
  padding: 12px 14px;
  border-left: 1px solid var(--qp-border);
}

.tape-item:first-child {
  border-left: 0;
}

.tape-item > span {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.tape-item strong {
  color: var(--qp-text);
  font-family: var(--qp-font-mono);
  font-size: 19px;
  font-variant-numeric: tabular-nums;
}

.tape-item small {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  font-variant-numeric: tabular-nums;
}

.chart-shell,
.history-table {
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.chart-heading,
.table-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px 8px;
}

.chart-heading h2,
.table-heading h2 {
  margin: 0;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 15px;
  font-weight: 600;
}

.chart-heading p {
  margin: 3px 0 0;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.chart-meta {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.table-heading span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.source-note {
  margin: 0;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  line-height: 1.6;
}

.tone-up {
  color: var(--qp-up);
}

.tone-down {
  color: var(--qp-down);
}

.tone-flat {
  color: var(--qp-muted);
}

@media (max-width: 760px) {
  .history-tape {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .tape-item:nth-child(3) {
    border-top: 1px solid var(--qp-border);
    border-left: 0;
  }

  .tape-item:nth-child(4) {
    border-top: 1px solid var(--qp-border);
  }

  .chart-heading,
  .table-heading {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
