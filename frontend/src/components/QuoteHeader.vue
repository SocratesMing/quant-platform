<script setup lang="ts">
import { computed } from 'vue'
import { dateTime, dateTimeInZone } from '@/utils/format'
import type { QuoteSnapshot } from '@/types'

const props = defineProps<{ quote: QuoteSnapshot | null; source?: string }>()

const tone = computed(() => ((props.quote?.change ?? 0) >= 0 ? 'up' : 'down'))
const effectiveStatus = computed(() => {
  if (props.quote?.freshness === 'stale') return 'stale'
  if (props.quote?.freshness === 'current' && props.quote.status === 'trading') return 'trading'
  return props.quote?.status ?? ''
})
const statusText = computed(() => {
  const status = effectiveStatus.value
  const labels: Record<string, string> = {
    trading: '交易中',
    close: '已收盘',
    stale: '数据过期',
    error: '取数失败',
  }
  return labels[status] ?? status
})

function format(value: number | undefined, digits = 2): string {
  if (value === undefined || value === null) return '--'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function compact(value: number | undefined): string {
  if (!value) return '--'
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (value >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}
</script>

<template>
  <div class="quote-header" v-loading="!quote">
    <div class="primary">
      <div class="title">
        <span class="code">{{ quote?.symbol }}</span>
        <el-tag v-if="quote?.source" size="small" effect="dark" type="info">{{ quote.source }}</el-tag>
        <el-tag
          v-if="effectiveStatus"
          size="small"
          effect="plain"
          :type="effectiveStatus === 'stale' || effectiveStatus === 'error' ? 'warning' : 'success'"
        >
          {{ statusText }}
        </el-tag>
      </div>
      <div class="price" :class="tone">
        {{ format(quote?.price, quote?.price && quote.price < 10 ? 4 : 2) }}
        <span class="change">
          {{ (quote?.change ?? 0) >= 0 ? '+' : '' }}{{ format(quote?.change) }}
          ({{ (quote?.change_pct ?? 0) >= 0 ? '+' : '' }}{{ format(quote?.change_pct) }}%)
        </span>
      </div>
      <div class="timestamp">
        数据时间 {{ dateTime(quote?.data_as_of) || '未知' }}
        <template v-if="quote?.fetched_at"> · 抓取于 {{ dateTimeInZone(quote.fetched_at) }}</template>
      </div>
    </div>
    <div class="grid">
      <div><label>今开</label><span>{{ format(quote?.open) }}</span></div>
      <div><label>昨收</label><span>{{ format(quote?.prev_close) }}</span></div>
      <div><label>最高</label><span class="up">{{ format(quote?.high) }}</span></div>
      <div><label>最低</label><span class="down">{{ format(quote?.low) }}</span></div>
      <div><label>成交量</label><span>{{ compact(quote?.volume) }}</span></div>
      <div><label>成交额</label><span>{{ compact(quote?.amount) }}</span></div>
      <div><label>振幅</label><span>{{ format(quote?.amplitude) }}%</span></div>
      <div><label>换手率</label><span>{{ format(quote?.turnover_rate) }}%</span></div>
      <div><label>买一</label><span class="down">{{ format(quote?.bid) }}</span></div>
      <div><label>卖一</label><span class="up">{{ format(quote?.ask) }}</span></div>
    </div>
  </div>
</template>

<style scoped>
.quote-header {
  display: flex;
  gap: 20px;
  align-items: flex-start;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
  border: 1px solid var(--qp-border);
}

.primary {
  min-width: 260px;
}

.title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.code {
  font-family: var(--qp-font-mono);
  color: var(--qp-muted-2);
  font-size: 16px;
  font-weight: 600;
}

.price {
  margin-top: 4px;
  color: var(--qp-text);
  font-family: var(--qp-font-data);
  font-size: 28px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.price.up {
  color: var(--qp-up);
}

.price.down {
  color: var(--qp-down);
}

.change {
  font-size: 15px;
  margin-left: 8px;
  font-weight: 500;
}

.timestamp {
  color: var(--qp-muted-2);
  font-size: 12px;
  margin-top: 4px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 8px 18px;
  flex: 1;
  min-width: 320px;
}

.grid > div {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.grid label {
  color: var(--qp-muted-2);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
