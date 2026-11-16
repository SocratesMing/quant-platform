<script setup lang="ts">
import { computed } from 'vue'
import { dateTime } from '@/utils/format'
import type { OrderBookResponse } from '@/types'

const props = defineProps<{ book: OrderBookResponse | null; digits?: number }>()

const maxVolume = computed(() => {
  if (!props.book) return 1
  const values = [...props.book.bids, ...props.book.asks].map((item) => item.volume)
  return Math.max(1, ...values)
})

const asks = computed(() => [...(props.book?.asks ?? [])].reverse())
const bids = computed(() => props.book?.bids ?? [])

function width(volume: number): string {
  return `${Math.min(100, (volume / maxVolume.value) * 100).toFixed(1)}%`
}

function price(value: number): string {
  const digits = props.digits ?? (value < 10 ? 4 : 2)
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

const imbalance = computed(() => {
  const bid = props.book?.bids_volume ?? 0
  const ask = props.book?.asks_volume ?? 0
  const total = bid + ask
  if (total <= 0) return 50
  return Number(((bid / total) * 100).toFixed(1))
})
</script>

<template>
  <div class="orderbook">
    <div class="head">
      <span>盘口</span>
      <span class="source">
        {{ book?.source ?? '--' }}
        <template v-if="book?.data_as_of"> · {{ dateTime(book.data_as_of) }}</template>
      </span>
    </div>

    <div class="imbalance">
      <div class="bar"><i :style="{ width: `${imbalance}%` }" /></div>
      <div class="legend">
        <span class="down">买盘 {{ imbalance }}%</span>
        <span class="up">卖盘 {{ (100 - imbalance).toFixed(1) }}%</span>
      </div>
    </div>

    <div class="table">
      <div v-for="level in asks" :key="`ask-${level.level}`" class="row ask">
        <span class="tag">卖{{ level.level }}</span>
        <span class="price up">{{ price(level.price) }}</span>
        <span class="volume">{{ level.volume.toLocaleString() }}</span>
        <i class="depth" :style="{ width: width(level.volume) }" />
      </div>
      <div class="spread">价差 {{ book?.spread ?? '--' }}</div>
      <div v-for="level in bids" :key="`bid-${level.level}`" class="row bid">
        <span class="tag">买{{ level.level }}</span>
        <span class="price down">{{ price(level.price) }}</span>
        <span class="volume">{{ level.volume.toLocaleString() }}</span>
        <i class="depth" :style="{ width: width(level.volume) }" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.orderbook {
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
  padding: 12px 14px;
}

.head {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  color: var(--qp-text-2);
  margin-bottom: 10px;
}

.source {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.imbalance {
  margin-bottom: 10px;
}

.imbalance .bar {
  height: 6px;
  border-radius: 4px;
  background: var(--qp-down-soft);
  overflow: hidden;
}

.imbalance .bar i {
  display: block;
  height: 100%;
  background: var(--qp-up);
}

.legend {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-top: 4px;
}

.table {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.row {
  display: grid;
  grid-template-columns: 34px 1fr 72px;
  align-items: center;
  gap: 8px;
  position: relative;
  padding: 3px 4px;
  border-radius: 4px;
  background: var(--qp-panel);
  overflow: hidden;
}

.row .tag {
  color: var(--qp-muted);
  z-index: 1;
}

.row .price,
.row .volume {
  z-index: 1;
}

.row .volume {
  text-align: right;
  color: var(--qp-text);
}

.depth {
  position: absolute;
  bottom: 0;
  left: 0;
  height: 2px;
  opacity: 0.72;
}

.row.ask .depth {
  background: var(--qp-up);
}

.row.bid .depth {
  background: var(--qp-down);
}

.spread {
  text-align: center;
  color: var(--qp-muted);
  font-size: 12px;
  padding: 4px 0;
  border-top: 1px dashed var(--qp-border-2);
  border-bottom: 1px dashed var(--qp-border-2);
  margin: 4px 0;
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
