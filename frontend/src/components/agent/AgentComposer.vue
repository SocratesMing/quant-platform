<script setup lang="ts">
import SymbolSearch from '@/components/SymbolSearch.vue'
import type { MarketKey, Period } from '@/types'

const props = withDefaults(
  defineProps<{
    question: string
    market: MarketKey
    symbol: string
    period: Period
    bars: number
    running?: boolean
    turnCount?: number
  }>(),
  { running: false, turnCount: 0 },
)

const emit = defineEmits<{
  'update:question': [value: string]
  'update:market': [value: MarketKey]
  'update:symbol': [value: string]
  'update:period': [value: Period]
  'update:bars': [value: number]
  send: []
  stop: []
}>()

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '外汇', value: 'forex' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
]

const periods: Array<{ label: string; value: Period }> = [
  { label: '5 分钟', value: '5m' },
  { label: '15 分钟', value: '15m' },
  { label: '60 分钟', value: '60m' },
  { label: '日线', value: '1d' },
  { label: '周线', value: '1w' },
]

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  if (!props.running && props.question.trim()) emit('send')
}
</script>

<template>
  <section class="agent-composer" aria-label="向策略研究助手提问">
    <div class="context-strip">
      <span class="context-label">分析范围</span>
      <el-select
        :model-value="market"
        size="small"
        style="width: 96px"
        aria-label="市场"
        @update:model-value="emit('update:market', $event as MarketKey)"
      >
        <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <SymbolSearch
        :market="market"
        :model-value="symbol"
        placeholder="搜索标的"
        width="190px"
        @update:model-value="emit('update:symbol', $event)"
      />
      <el-select
        :model-value="period"
        size="small"
        style="width: 104px"
        aria-label="周期"
        @update:model-value="emit('update:period', $event as Period)"
      >
        <el-option v-for="item in periods" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-input-number
        :model-value="bars"
        :min="50"
        :max="5000"
        :step="50"
        size="small"
        controls-position="right"
        style="width: 112px"
        aria-label="K线数量"
        @update:model-value="emit('update:bars', Number($event ?? 500))"
      />
      <span class="context-tail">K 线</span>
    </div>

    <div class="input-shell">
      <el-input
        :model-value="question"
        type="textarea"
        resize="none"
        :autosize="{ minRows: 2, maxRows: 7 }"
        placeholder="描述研究问题或策略规则，例如：用 RSI 做 EURUSD 小时级反转策略，超卖买入、回到中位卖出，并回测最近 500 根 K 线"
        @update:model-value="emit('update:question', $event)"
        @keydown="onKeydown"
      />
      <el-button
        v-if="running"
        class="submit-button stop"
        type="danger"
        circle
        title="停止生成"
        aria-label="停止生成"
        @click="emit('stop')"
      >
        <el-icon><VideoPause /></el-icon>
      </el-button>
      <el-button
        v-else
        class="submit-button"
        type="primary"
        circle
        :disabled="!question.trim()"
        title="发送（Enter）"
        aria-label="发送"
        @click="emit('send')"
      >
        <el-icon><Promotion /></el-icon>
      </el-button>
    </div>

    <footer>
      <span>Enter 发送 · Shift+Enter 换行 · 自动校验、回测并保存策略</span>
      <span>{{ turnCount }} 轮问答</span>
    </footer>
  </section>
</template>

<style scoped>
.agent-composer {
  flex: 0 0 auto;
  padding: 10px 14px 11px;
  border-top: 1px solid var(--qp-border);
  background: color-mix(in srgb, var(--qp-panel) 94%, transparent);
  backdrop-filter: blur(10px);
}

.context-strip {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.context-label {
  margin-right: 2px;
  color: var(--qp-muted);
  font-size: 11.5px;
}

.context-tail {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.input-shell {
  position: relative;
}

.input-shell :deep(.el-textarea__inner) {
  min-height: 62px !important;
  padding: 10px 50px 10px 12px;
  border-color: var(--qp-border);
  background: var(--qp-panel-2);
  font-size: 13px;
  line-height: 1.7;
  box-shadow: none;
}

.input-shell :deep(.el-textarea__inner:focus) {
  border-color: var(--qp-accent-border);
  background: var(--qp-panel);
}

.submit-button {
  position: absolute;
  right: 9px;
  bottom: 9px;
  width: 32px;
  height: 32px;
  padding: 0;
}

.submit-button.stop {
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--el-color-danger) 16%, transparent);
}

footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 6px;
  color: var(--qp-muted-2);
  font-size: 11px;
}

@media (max-width: 720px) {
  .agent-composer {
    padding-inline: 10px;
  }

  .context-strip :deep(.symbol-search) {
    width: 100% !important;
  }

  footer span:first-child {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}
</style>
