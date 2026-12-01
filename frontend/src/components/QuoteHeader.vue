<script setup lang="ts">
import { computed } from 'vue'
import { dateTime, dateTimeInZone } from '@/utils/format'
import type { QuoteSnapshot } from '@/types'

const props = defineProps<{ quote: QuoteSnapshot | null; source?: string; loading?: boolean }>()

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
  <div class="quote-header" :class="tone" v-loading="props.loading ?? !quote">
    <div class="primary">
      <div class="title">
        <span class="code-badge code">{{ quote?.symbol || '--' }}</span>
        <span v-if="quote?.source" class="source-chip">{{ quote.source }}</span>
        <el-tag
          v-if="effectiveStatus"
          size="small"
          effect="plain"
          :type="effectiveStatus === 'stale' || effectiveStatus === 'error' ? 'warning' : 'success'"
        >
          {{ statusText }}
        </el-tag>
      </div>
      <div class="price-row">
        <span class="price data-value" :class="tone">
          {{ format(quote?.price, quote?.price && quote.price < 10 ? 4 : 2) }}
        </span>
        <span class="pct-badge change-pill" :class="tone">
          {{ (quote?.change ?? 0) >= 0 ? '+' : '' }}{{ format(quote?.change) }}
          ({{ (quote?.change_pct ?? 0) >= 0 ? '+' : '' }}{{ format(quote?.change_pct) }}%)
        </span>
      </div>
      <div class="timestamp data-value">
        数据时间 {{ dateTime(quote?.data_as_of) || '未知' }}
        <template v-if="quote?.fetched_at"> · 抓取于 {{ dateTimeInZone(quote.fetched_at) }}</template>
      </div>
    </div>
    <div class="grid">
      <div><label>今开</label><span class="data-value">{{ format(quote?.open) }}</span></div>
      <div><label>昨收</label><span class="data-value">{{ format(quote?.prev_close) }}</span></div>
      <div><label>最高</label><span class="data-value up">{{ format(quote?.high) }}</span></div>
      <div><label>最低</label><span class="data-value down">{{ format(quote?.low) }}</span></div>
      <div><label>成交量</label><span class="data-value">{{ compact(quote?.volume) }}</span></div>
      <div><label>成交额</label><span class="data-value">{{ compact(quote?.amount) }}</span></div>
      <div><label>振幅</label><span class="data-value">{{ format(quote?.amplitude) }}%</span></div>
      <div><label>换手率</label><span class="data-value">{{ format(quote?.turnover_rate) }}%</span></div>
      <div><label>买一</label><span class="data-value down">{{ format(quote?.bid) }}</span></div>
      <div><label>卖一</label><span class="data-value up">{{ format(quote?.ask) }}</span></div>
    </div>
  </div>
</template>

<style scoped>
.quote-header {
  display: flex;
  gap: 20px;
  align-items: stretch;
  flex-wrap: wrap;
  padding: 14px 16px;
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
  border: 1px solid var(--qp-border);
  border-left: 3px solid var(--qp-border-2);
}

.quote-header.up {
  border-left-color: var(--qp-up);
  background: linear-gradient(90deg, color-mix(in srgb, var(--qp-up) 6%, var(--qp-panel)) 0%, var(--qp-panel) 32%);
}

.quote-header.down {
  border-left-color: var(--qp-down);
  background: linear-gradient(90deg, color-mix(in srgb, var(--qp-down) 6%, var(--qp-panel)) 0%, var(--qp-panel) 32%);
}

.primary {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 280px;
}

.title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.code {
  font-size: 13px;
  font-weight: 600;
}

.price-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 6px;
}

.price {
  color: var(--qp-text);
  font-size: 32px;
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: -0.03em;
}

.price.up {
  color: var(--qp-up);
}

.price.down {
  color: var(--qp-down);
}

.change-pill {
  font-size: 13px;
  padding: 3px 8px;
}

.timestamp {
  color: var(--qp-muted);
  font-size: 11.5px;
  margin-top: 6px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(108px, 1fr));
  gap: 1px;
  flex: 1;
  min-width: 340px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-border);
}

.grid > div {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  padding: 6px 10px;
  background: var(--qp-panel);
  font-size: 13px;
}

.grid label {
  color: var(--qp-muted);
  font-size: 11px;
}

.grid span {
  color: var(--qp-text);
  font-weight: 500;
}

.up {
  color: var(--qp-up) !important;
}

.down {
  color: var(--qp-down) !important;
}

@media (max-width: 900px) {
  .grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
