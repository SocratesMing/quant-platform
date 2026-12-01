<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { EChartsOption } from 'echarts'
import { marketApi } from '@/api'
import EChart from '@/components/EChart.vue'
import { chartPalette } from '@/utils/chartTheme'
import { bpsText, pairBondTenors } from '@/utils/bondYields'
import { useThemeStore } from '@/stores/theme'
import type { BondYieldCurve, BondYieldOverview, BondYieldPoint } from '@/types'

const props = withDefaults(
  defineProps<{
    refreshSignal?: number
  }>(),
  { refreshSignal: 0 },
)

const theme = useThemeStore()
const router = useRouter()
const data = ref<BondYieldOverview | null>(null)
const loading = ref(false)
const error = ref('')

const chinaCurve = computed(() => data.value?.curves.find((curve) => curve.region === 'cn') ?? null)
const usCurve = computed(() => data.value?.curves.find((curve) => curve.region === 'us') ?? null)
const rows = computed(() =>
  pairBondTenors(chinaCurve.value?.points ?? [], usCurve.value?.points ?? []),
)
const warnings = computed(() => data.value?.warnings ?? [])
const asOf = computed(() => {
  const china = chinaCurve.value?.as_of
  const us = usCurve.value?.as_of
  if (china && us && china !== us) return `中 ${china} / 美 ${us}`
  return china || us || '--'
})
const sources = computed(() =>
  [...new Set(data.value?.curves.map((curve) => curve.source).filter(Boolean) ?? [])].join(' · '),
)

function pointAt(curve: BondYieldCurve | null, tenor: number): BondYieldPoint | null {
  return curve?.points.find((point) => point.tenor_years === tenor) ?? null
}

function yieldText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '--'
  return `${value.toFixed(2)}%`
}

function tone(value: number | null | undefined): 'up' | 'down' | 'flat' {
  if (!value) return 'flat'
  return value > 0 ? 'up' : 'down'
}

const metrics = computed(() => {
  const china10 = pointAt(chinaCurve.value, 10)
  const us10 = pointAt(usCurve.value, 10)
  return [
    {
      label: '中国 10Y',
      value: yieldText(china10?.yield_pct),
      note: bpsText(china10?.change_bps),
      tone: tone(china10?.change_bps),
    },
    {
      label: '中国 2s10s',
      value: bpsText(chinaCurve.value?.spread_2s10s_bps),
      note: '10Y − 2Y',
      tone: 'flat' as const,
    },
    {
      label: '美国 10Y',
      value: yieldText(us10?.yield_pct),
      note: bpsText(us10?.change_bps),
      tone: tone(us10?.change_bps),
    },
    {
      label: '美国 2s10s',
      value: bpsText(usCurve.value?.spread_2s10s_bps),
      note: '10Y − 2Y',
      tone: 'flat' as const,
    },
  ]
})

const chartOption = computed<EChartsOption>(() => {
  const palette = chartPalette(theme.isDark)
  const china = rows.value.map((row) => row.china_yield_pct)
  const us = rows.value.map((row) => row.us_yield_pct)
  const numbers = [...china, ...us].filter((value): value is number => value !== null)
  const low = numbers.length ? Math.min(...numbers) : 0
  const high = numbers.length ? Math.max(...numbers) : 5
  const pad = Math.max(0.15, (high - low) * 0.12)
  const chinaColor = theme.isDark ? '#f07a72' : '#b73e3a'
  const usColor = theme.isDark ? '#7da1ea' : '#3157a4'

  return {
    animationDuration: 420,
    tooltip: {
      trigger: 'axis',
      backgroundColor: palette.tooltipBg,
      borderColor: palette.tooltipBorder,
      textStyle: { color: palette.text, fontSize: 12 },
      valueFormatter: (value) => `${Number(value).toFixed(2)}%`,
    },
    grid: { left: 46, right: 18, top: 32, bottom: 32, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: rows.value.map((row) => row.label),
      axisLine: { lineStyle: { color: palette.axis } },
      axisTick: { show: false },
      axisLabel: { color: palette.muted, fontSize: 11 },
    },
    yAxis: {
      type: 'value',
      name: '收益率',
      nameTextStyle: { color: palette.muted, fontSize: 11 },
      min: Math.max(0, Number((low - pad).toFixed(2))),
      max: Number((high + pad).toFixed(2)),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: palette.muted, formatter: '{value}%' },
      splitLine: { lineStyle: { color: palette.grid } },
    },
    series: [
      {
        name: '中国国债',
        type: 'line',
        data: china,
        smooth: 0.22,
        showSymbol: true,
        symbolSize: 6,
        connectNulls: false,
        lineStyle: { width: 2.4, color: chinaColor },
        itemStyle: { color: chinaColor },
        emphasis: { focus: 'series' },
      },
      {
        name: '美国国债',
        type: 'line',
        data: us,
        smooth: 0.22,
        showSymbol: true,
        symbolSize: 6,
        connectNulls: false,
        lineStyle: { width: 2.4, color: usColor },
        itemStyle: { color: usColor },
        emphasis: { focus: 'series' },
      },
    ],
  }
})

async function load(notify = false) {
  loading.value = true
  try {
    data.value = await marketApi.bondYields()
    error.value = ''
    if (notify) ElMessage.success('国债收益率已刷新')
  } catch (err) {
    error.value = (err as { message?: string }).message ?? '国债收益率加载失败'
    if (notify) ElMessage.error(error.value)
  } finally {
    loading.value = false
  }
}

function openHistory(row: { tenor_years: number }) {
  void router.push({
    path: `/detail/bond/${row.tenor_years}`,
    query: { from: 'markets' },
  })
}

watch(
  () => props.refreshSignal,
  () => void load(true),
)

onMounted(() => void load())
</script>

<template>
  <div class="bond-panel" v-loading="loading && !data" element-loading-text="正在获取中美国债收益率…">
    <div class="curve-meta">
      <div class="legend">
        <span class="legend-item china"><i />中国国债</span>
        <span class="legend-item us"><i />美国国债</span>
      </div>
      <span class="as-of">数据日期 {{ asOf }}</span>
    </div>

    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-alert
      v-for="warning in warnings"
      :key="warning"
      :title="warning"
      type="warning"
      :closable="false"
      show-icon
    />

    <div class="rate-tape" aria-label="国债收益率摘要">
      <div v-for="metric in metrics" :key="metric.label" class="rate-item">
        <span class="rate-label">{{ metric.label }}</span>
        <strong class="rate-value">{{ metric.value }}</strong>
        <span class="rate-note" :class="`tone-${metric.tone}`">{{ metric.note }}</span>
      </div>
    </div>

    <figure class="curve-figure">
      <figcaption>
        <span>关键期限收益率曲线</span>
        <small>同一纵轴比较绝对收益率</small>
      </figcaption>
      <EChart :option="chartOption" height="340px" :loading="loading" />
    </figure>

    <div class="table-shell">
      <el-table
        :data="rows"
        size="small"
        row-key="tenor_years"
        empty-text="暂无收益率数据"
        @row-click="openHistory"
      >
        <el-table-column prop="label" label="期限" width="72" />
        <el-table-column label="中国收益率" min-width="118" align="right">
          <template #default="{ row }">{{ yieldText(row.china_yield_pct) }}</template>
        </el-table-column>
        <el-table-column label="中国变动" min-width="104" align="right">
          <template #default="{ row }">
            <span :class="`tone-${tone(row.china_change_bps)}`">{{ bpsText(row.china_change_bps) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="美国收益率" min-width="118" align="right">
          <template #default="{ row }">{{ yieldText(row.us_yield_pct) }}</template>
        </el-table-column>
        <el-table-column label="美国变动" min-width="104" align="right">
          <template #default="{ row }">
            <span :class="`tone-${tone(row.us_change_bps)}`">{{ bpsText(row.us_change_bps) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="中美利差" min-width="112" align="right">
          <template #default="{ row }">{{ bpsText(row.cross_market_bps) }}</template>
        </el-table-column>
        <el-table-column label="走势" width="76" align="center">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openHistory(row)">K线</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <p v-if="sources" class="source-line">
      来源：{{ sources }}。收益率单位为百分比，变动与利差单位为基点（bp）。点击期限行查看收益率 K 线。
    </p>
  </div>
</template>

<style scoped>
.bond-panel {
  display: flex;
  min-height: 360px;
  flex-direction: column;
  gap: 12px;
}

.curve-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.legend {
  display: flex;
  align-items: center;
  gap: 16px;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--qp-text-2);
}

.legend-item i {
  width: 20px;
  height: 2px;
  border-radius: 2px;
}

.legend-item.china i {
  background: #b73e3a;
}

.legend-item.us i {
  background: #3157a4;
}

.as-of {
  font-variant-numeric: tabular-nums;
}

.rate-tape {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.rate-item {
  display: grid;
  min-width: 0;
  gap: 2px;
  padding: 10px 12px;
  border-left: 1px solid var(--qp-border);
}

.rate-item:first-child {
  border-left: 0;
}

.rate-label {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.rate-value {
  overflow: hidden;
  color: var(--qp-text);
  font-family: var(--qp-font-mono);
  font-size: 18px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rate-note {
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  font-variant-numeric: tabular-nums;
}

.curve-figure {
  margin: 0;
  padding: 10px 12px 4px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.curve-figure figcaption {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  color: var(--qp-text-2);
  font-size: 13px;
}

.curve-figure small {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  font-weight: 400;
}

.table-shell {
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
}

:deep(.el-table__row) {
  cursor: pointer;
}

.source-line {
  margin: 0;
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  line-height: 1.55;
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
  .curve-meta,
  .curve-figure figcaption {
    align-items: flex-start;
    flex-direction: column;
  }

  .rate-tape {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rate-item:nth-child(3) {
    border-top: 1px solid var(--qp-border);
    border-left: 0;
  }

  .rate-item:nth-child(4) {
    border-top: 1px solid var(--qp-border);
  }
}
</style>
