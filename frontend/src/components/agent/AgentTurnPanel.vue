<script setup lang="ts">
import { computed, ref } from 'vue'
import AgentProgressTimeline from '@/components/agent/AgentProgressTimeline.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import type { QaTurn } from '@/stores/agent'

const props = defineProps<{
  turn: QaTurn
}>()

const emit = defineEmits<{
  copy: [turn: QaTurn]
  openStrategy: [turn: QaTurn]
  openBacktest: [turn: QaTurn]
  openReport: [turn: QaTurn]
}>()

const showChart = ref(false)
const showCode = ref(false)
const codeLineCount = computed(() => (props.turn.code ? props.turn.code.split('\n').length : 0))

function pct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(2)}%`
}

function tone(value: number | undefined): 'up' | 'down' | 'flat' {
  if (!value) return 'flat'
  return value > 0 ? 'up' : 'down'
}

const metrics = computed(() => {
  const item = props.turn.result?.metrics
  if (!item) return []
  return [
    {
      label: '总收益',
      value: pct(item.total_return),
      tone: tone(item.total_return),
      emphasis: true,
    },
    {
      label: '年化',
      value: pct(item.annual_return),
      tone: tone(item.annual_return),
    },
    {
      label: '最大回撤',
      value: pct(item.max_drawdown),
      tone: 'down' as const,
    },
    {
      label: '夏普',
      value: item.sharpe_ratio.toFixed(2),
      tone: 'flat' as const,
    },
    {
      label: '胜率',
      value: pct(item.win_rate),
      tone: 'flat' as const,
    },
    {
      label: '成交',
      value: `${item.trade_count} 笔`,
      tone: 'flat' as const,
    },
  ]
})

const stateLabel = computed(() => {
  if (props.turn.status === 'running') return '执行中'
  if (props.turn.status === 'error') return '失败'
  if (props.turn.validated && props.turn.result) return '已完成'
  return '已生成'
})
</script>

<template>
  <article class="agent-turn" :class="`state-${turn.status}`">
    <div class="question-note">
      <span class="question-mark" aria-hidden="true">问</span>
      <p>{{ turn.question }}</p>
      <span class="turn-state" :class="`state-${turn.status}`">{{ stateLabel }}</span>
    </div>

    <div class="agent-response">
      <AgentProgressTimeline
        v-if="turn.progress.length"
        :progress="turn.progress"
        :status="turn.status"
      />

      <el-alert
        v-for="(warning, index) in turn.warnings"
        :key="`warning-${index}`"
        type="warning"
        :closable="false"
        show-icon
        :title="warning"
      />
      <el-alert
        v-if="turn.error"
        type="error"
        :closable="false"
        show-icon
        :title="turn.error"
      />

      <details v-if="turn.status === 'running' && turn.tokens" class="live-output">
        <summary>实时分析输出</summary>
        <pre>{{ turn.tokens }}</pre>
      </details>

      <div v-if="turn.message" class="answer-copy">{{ turn.message }}</div>

      <section v-if="turn.result?.metrics" class="result-note">
        <header>
          <div>
            <span class="result-label">回测结论</span>
            <span class="result-meta">
              {{ turn.result.market }}/{{ turn.result.symbol }} · {{ turn.result.period }} ·
              {{ turn.result.engine }} · {{ turn.result.durationMs.toFixed(0) }} ms
              <template v-if="turn.result.runId"> · run #{{ turn.result.runId }}</template>
            </span>
          </div>
          <el-button
            v-if="turn.result.runId"
            link
            type="primary"
            size="small"
            @click="emit('openReport', turn)"
          >
            完整报告
          </el-button>
        </header>

        <div class="metric-ribbon">
          <div
            v-for="metric in metrics"
            :key="metric.label"
            class="metric-cell"
            :class="[`tone-${metric.tone}`, { emphasis: metric.emphasis }]"
          >
            <span>{{ metric.label }}</span>
            <strong>{{ metric.value }}</strong>
          </div>
        </div>

        <button
          v-if="turn.result.equity.length"
          type="button"
          class="disclosure-button"
          @click="showChart = !showChart"
        >
          <el-icon><TrendCharts /></el-icon>
          {{ showChart ? '收起权益曲线' : '查看权益曲线' }}
        </button>
        <EquityCurveChart v-if="showChart && turn.result.equity.length" :equity="turn.result.equity" height="300px" />

        <details v-if="turn.result.logs.length" class="result-logs">
          <summary>执行日志 · {{ turn.result.logs.length }} 条</summary>
          <pre>{{ turn.result.logs.slice(-20).join('\n') }}</pre>
        </details>
      </section>

      <section v-if="turn.code" class="code-note">
        <header>
          <div class="code-title">
            <span>策略代码</span>
            <el-tag v-if="turn.validated" size="small" type="success" effect="plain">校验通过</el-tag>
            <el-tag v-else size="small" type="warning" effect="plain">待校验</el-tag>
            <span class="line-count">{{ codeLineCount }} 行</span>
          </div>
          <div class="code-actions">
            <el-button link size="small" @click="emit('copy', turn)">复制</el-button>
            <el-button v-if="turn.strategyId" link size="small" @click="emit('openStrategy', turn)">
              打开策略
            </el-button>
            <el-button v-if="turn.strategyId" link size="small" @click="emit('openBacktest', turn)">
              重新回测
            </el-button>
          </div>
        </header>

        <div v-if="turn.paramSpecs.length" class="param-strip">
          <span v-for="spec in turn.paramSpecs.slice(0, 8)" :key="spec.name">
            {{ spec.label || spec.name }} <b>{{ spec.default }}</b>
          </span>
        </div>

        <button type="button" class="disclosure-button code-toggle" @click="showCode = !showCode">
          <el-icon><Document /></el-icon>
          {{ showCode ? '收起代码' : '展开代码' }}
        </button>
        <pre v-if="showCode" class="code-view">{{ turn.code }}</pre>
      </section>
    </div>
  </article>
</template>

<style scoped>
.agent-turn {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.question-note {
  display: flex;
  max-width: min(78%, 780px);
  align-self: flex-end;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 11px;
  border: 1px solid var(--qp-accent-border);
  border-radius: var(--qp-radius) var(--qp-radius) 2px var(--qp-radius);
  background: var(--qp-accent-bg);
  color: var(--qp-text);
}

.question-note p {
  flex: 1;
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.question-mark {
  display: grid;
  width: 20px;
  height: 20px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 50%;
  background: var(--qp-panel);
  color: var(--qp-accent-text);
  font-size: 10px;
  font-weight: 700;
}

.turn-state {
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--qp-muted-2);
  font-size: 9.5px;
}

.turn-state.state-error {
  color: var(--el-color-danger);
}

.turn-state.state-running {
  color: var(--qp-accent-text);
}

.agent-response {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
  padding-left: 14px;
  border-left: 2px solid color-mix(in srgb, var(--qp-accent) 42%, var(--qp-border));
}

.live-output,
.result-logs {
  padding: 7px 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
}

.live-output summary,
.result-logs summary {
  color: var(--qp-muted);
  font-size: 10.5px;
  cursor: pointer;
}

.live-output pre,
.result-logs pre {
  max-height: 180px;
  margin: 7px 0 0;
  overflow: auto;
  color: var(--qp-muted);
  font-size: 10.5px;
  line-height: 1.65;
  white-space: pre-wrap;
}

.answer-copy {
  color: var(--qp-text);
  font-size: 13px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-word;
}

.result-note,
.code-note {
  padding: 11px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.result-note > header,
.code-note > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.result-note > header > div,
.code-title {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.result-label,
.code-title > span:first-child {
  color: var(--qp-text);
  font-size: 12px;
  font-weight: 600;
}

.result-meta,
.line-count {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: 9.5px;
}

.metric-ribbon {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  margin-top: 9px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-xs);
}

.metric-cell {
  display: grid;
  min-width: 0;
  gap: 2px;
  padding: 7px 8px;
  border-left: 1px solid var(--qp-border);
}

.metric-cell:first-child {
  border-left: 0;
}

.metric-cell > span {
  color: var(--qp-muted);
  font-size: 9.5px;
}

.metric-cell strong {
  overflow: hidden;
  color: var(--qp-text);
  font-family: var(--qp-font-mono);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.metric-cell.emphasis {
  background: var(--qp-panel-2);
}

.metric-cell.tone-up strong {
  color: var(--qp-up);
}

.metric-cell.tone-down strong {
  color: var(--qp-down);
}

.disclosure-button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
  padding: 3px 0;
  border: 0;
  background: transparent;
  color: var(--qp-accent-text);
  font: inherit;
  font-size: 10.5px;
  cursor: pointer;
}

.disclosure-button:hover {
  text-decoration: underline;
}

.result-logs {
  margin-top: 8px;
}

.code-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.param-strip {
  display: flex;
  gap: 5px;
  margin-top: 8px;
  flex-wrap: wrap;
}

.param-strip span {
  padding: 2px 6px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  color: var(--qp-muted);
  font-size: 9.5px;
}

.param-strip b {
  color: var(--qp-text-2);
  font-family: var(--qp-font-mono);
  font-weight: 500;
}

.code-toggle {
  margin-top: 6px;
}

.code-view {
  max-height: 380px;
  margin: 6px 0 0;
  overflow: auto;
  padding: 11px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-3);
  color: var(--qp-text-2);
  font-size: 11px;
  line-height: 1.65;
  white-space: pre;
}

@media (max-width: 720px) {
  .question-note {
    max-width: 92%;
  }

  .metric-ribbon {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .metric-cell:nth-child(4) {
    border-top: 1px solid var(--qp-border);
    border-left: 0;
  }

  .metric-cell:nth-child(5),
  .metric-cell:nth-child(6) {
    border-top: 1px solid var(--qp-border);
  }
}
</style>
