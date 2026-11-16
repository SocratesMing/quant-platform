<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAgentStore, type QaTurn } from '@/stores/agent'
import type { AgentSessionSummary, MarketKey, Period } from '@/types'
import MetricCard from '@/components/MetricCard.vue'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'

const router = useRouter()
const store = useAgentStore()

const question = ref('')
const market = ref<MarketKey>('a_share')
const symbol = ref('000001')
const period = ref<Period>('1d')
const bars = ref(500)
const scroller = ref<HTMLElement | null>(null)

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

const quickPrompts = [
  '用双均线做一个趋势策略，标的 000001，日线，快线 5 慢线 20',
  '写一个 RSI 超卖反转策略，用于 EURUSD 60 分钟线，只做多',
  '用 20 日通道突破 + ATR 止损做一个螺纹钢 RB0 日线策略',
  '用动量轮动做一个 AAPL 日线策略，动量窗口 20 天',
]

const status = computed(() => store.status)

function pct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(2)}%`
}

function tone(value: number | undefined): 'up' | 'down' | 'default' {
  if (!value) return 'default'
  return value > 0 ? 'up' : 'down'
}

function progressIcon(kind: string): string {
  return kind === 'tool' ? 'Tools' : 'Compass'
}

/** 后端返回的是 UTC 无时区时间（SQLite），这里补上 Z 再本地化展示 */
function toDate(value: string): Date | null {
  if (!value) return null
  const text = value.includes('T') ? value : value.replace(' ', 'T')
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : date
}

function formatTime(value: string): string {
  const date = toDate(value)
  if (!date) return value || ''
  const pad = (input: number) => String(input).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

async function scrollBottom() {
  await nextTick()
  const el = scroller.value
  if (el) el.scrollTop = el.scrollHeight
}

watch(
  () => store.turns.map((turn) => turn.progress.length + turn.tokens.length).join('|'),
  () => void scrollBottom(),
)

async function send(text?: string) {
  const message = (text ?? question.value).trim()
  if (!message) return
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请稍候')
    return
  }
  question.value = ''
  await store.ask({
    message,
    market: market.value,
    symbol: symbol.value || null,
    period: period.value,
    bars: bars.value,
  })
  await scrollBottom()
}

async function copyCode(turn: QaTurn) {
  try {
    await navigator.clipboard.writeText(turn.code)
    ElMessage.success('策略代码已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择代码')
  }
}

function openStrategy(turn: QaTurn) {
  if (!turn.strategyId) return
  void router.push(`/strategies/${turn.strategyId}/panel`)
}

async function runBacktestAgain(turn: QaTurn) {
  if (!turn.strategyId) return
  void router.push({ path: '/backtests', query: { strategy_id: String(turn.strategyId) } })
}

/** 这一轮已经跑出回测，直接进报告页看买卖点 / 订单 / 日志。 */
function openReport(turn: QaTurn) {
  const runId = turn.result?.runId
  if (!runId) return
  void router.push({ name: 'backtest-report', params: { id: runId } })
}

function newSession() {
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请稍候')
    return
  }
  store.reset()
  scrollBottom()
}

async function openSession(session: AgentSessionSummary) {
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请稍候')
    return
  }
  if (store.activeSessionId === session.id && store.turns.length) return
  try {
    const detail = await store.openSession(session.id)
    if (detail.market && markets.some((item) => item.value === detail.market)) {
      market.value = detail.market as MarketKey
    }
    if (detail.symbol) symbol.value = detail.symbol
    if (detail.period && periods.some((item) => item.value === detail.period)) {
      period.value = detail.period as Period
    }
    await scrollBottom()
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '读取会话失败')
  }
}

async function removeSession(session: AgentSessionSummary) {
  try {
    await store.deleteSession(session.id)
    ElMessage.success('已删除该会话')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '删除失败')
  }
}

async function clearHistory() {
  if (!store.sessions.length) return
  try {
    await ElMessageBox.confirm('清空后所有问答历史（含生成的策略记录）都会被删除，确认继续？', '清空历史会话', {
      type: 'warning',
      confirmButtonText: '清空',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    const removed = await store.clearSessions()
    ElMessage.success(`已清空 ${removed} 个会话`)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '清空失败')
  }
}

onMounted(async () => {
  await store.loadStatus()
  await store.loadSessions()
})
</script>

<template>
  <div class="agent page-stack">
    <el-card shadow="never" class="config">
      <div class="config-row">
        <div class="status-block">
          <div class="section-title">
            <el-icon><MagicStick /></el-icon>
            运行配置
            <el-tag v-if="status" size="small" effect="plain" type="primary">
              {{ status.framework }} {{ status.framework_version }}
            </el-tag>
            <el-tag v-if="status" size="small" :type="status.configured ? 'success' : 'warning'" effect="dark">
              {{ status.configured ? `${status.provider_label} · ${status.model}` : '未配置大模型（规则兜底）' }}
            </el-tag>
          </div>
          <div class="status-hint">
            用自然语言描述策略，Agent 会调用平台行情工具写代码、自检，并自动回测；产出会保存为策略，可在策略管理与回测中心继续迭代。
          </div>
          <el-alert
            v-if="status && !status.configured"
            type="warning"
            :closable="false"
            show-icon
            class="status-alert"
            :title="status.hint || '未配置大模型，当前使用内置规则模板'"
          >
            <template #default>
              <span class="link" @click="router.push('/settings')">前往设置填写大模型 URL 与 API Key</span>
            </template>
          </el-alert>
        </div>

        <div class="context">
          <el-select v-model="market" style="width: 110px">
            <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <SymbolSearch
            :market="market"
            :model-value="symbol"
            placeholder="搜索标的"
            width="220px"
            @update:model-value="(value: string) => (symbol = value)"
          />
          <el-select v-model="period" style="width: 110px">
            <el-option v-for="item in periods" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-input-number v-model="bars" :min="50" :max="5000" :step="50" style="width: 130px" />
          <el-button @click="newSession()">
            <el-icon><Plus /></el-icon>新建会话
          </el-button>
        </div>
      </div>

      <div class="prompts">
        <el-tag
          v-for="prompt in quickPrompts"
          :key="prompt"
          class="prompt"
          effect="plain"
          size="small"
          @click="send(prompt)"
        >
          {{ prompt }}
        </el-tag>
      </div>
    </el-card>

    <div class="workbench">
      <el-card shadow="never" class="history">
        <template #header>
          <div class="history-head">
            <span class="section-title">
              <el-icon><ChatLineSquare /></el-icon>
              历史会话
            </span>
            <el-button link size="small" :disabled="!store.sessions.length" @click="clearHistory()">
              清空
            </el-button>
          </div>
        </template>

        <div v-loading="store.historyLoading" class="history-list">
          <el-empty v-if="!store.sessions.length" description="还没有历史会话" :image-size="60" />
          <div
            v-for="session in store.sessions"
            :key="session.id"
            class="history-item"
            :class="{ active: session.id === store.activeSessionId }"
            @click="openSession(session)"
          >
            <div class="history-title">{{ session.title || '新的会话' }}</div>
            <div class="history-preview">{{ session.preview || '（本轮没有产出说明）' }}</div>
            <div class="history-meta">
              <el-tag v-if="session.market" size="small" effect="plain">{{ session.market }}</el-tag>
              <span>{{ session.turn_count }} 轮</span>
              <span class="history-time">{{ formatTime(session.updated_at) }}</span>
              <el-button link size="small" class="history-delete" @click.stop="removeSession(session)">
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
          </div>
        </div>
      </el-card>

      <div class="main">
        <div ref="scroller" class="chat">
      <el-empty
        v-if="!store.turns.length"
        description="描述你的策略想法，例如「用双均线做 000001 的日线趋势策略」"
        :image-size="90"
      />

      <div v-for="turn in store.turns" :key="turn.id" class="turn">
        <div class="bubble user">{{ turn.question }}</div>

        <el-card shadow="never" class="bubble assistant">
          <div class="progress">
            <div v-for="(item, index) in turn.progress" :key="index" class="progress-item">
              <el-icon class="progress-icon" :class="{ active: item.active }">
                <component :is="item.active ? 'Loading' : progressIcon(item.kind)" />
              </el-icon>
              <span class="progress-label">{{ item.label }}</span>
              <span v-if="item.detail" class="progress-detail">{{ item.detail }}</span>
            </div>
          </div>

          <el-alert
            v-for="(warning, index) in turn.warnings"
            :key="`w-${index}`"
            type="warning"
            :closable="false"
            show-icon
            class="inline-alert"
            :title="warning"
          />

          <el-alert
            v-if="turn.error"
            type="error"
            :closable="false"
            show-icon
            class="inline-alert"
            :title="turn.error"
          />

          <pre v-if="turn.status === 'running' && turn.tokens" class="thinking mono">{{ turn.tokens }}</pre>

          <div v-if="turn.message" class="answer">{{ turn.message }}</div>

          <template v-if="turn.result && turn.result.metrics">
            <div class="result-head">
              <span class="section-title">回测结果</span>
              <span class="muted">
                {{ turn.result.market }}/{{ turn.result.symbol }} · {{ turn.result.period }} ·
                {{ turn.result.engine }} · {{ turn.result.durationMs.toFixed(0) }} ms
                <template v-if="turn.result.runId">· run #{{ turn.result.runId }}</template>
              </span>
            </div>

            <div class="metric-grid">
              <MetricCard
                label="总收益率"
                :value="pct(turn.result.metrics.total_return)"
                :tone="tone(turn.result.metrics.total_return)"
                primary
              />
              <MetricCard
                label="年化收益"
                :value="pct(turn.result.metrics.annual_return)"
                :tone="tone(turn.result.metrics.annual_return)"
              />
              <MetricCard label="夏普比率" :value="turn.result.metrics.sharpe_ratio.toFixed(3)" tone="accent" />
              <MetricCard
                label="最大回撤"
                :value="pct(turn.result.metrics.max_drawdown)"
                tone="down"
              />
              <MetricCard label="胜率" :value="pct(turn.result.metrics.win_rate)" />
              <MetricCard label="成交笔数" :value="turn.result.metrics.trade_count" unit="笔" />
              <MetricCard label="换手率" :value="turn.result.metrics.turnover.toFixed(2)" />
              <MetricCard
                label="期末权益"
                :value="turn.result.metrics.final_equity.toLocaleString('zh-CN', { maximumFractionDigits: 0 })"
                unit="元"
              />
            </div>

            <div v-if="turn.result.equity.length" class="chart">
              <EquityCurveChart :equity="turn.result.equity" height="320px" />
            </div>
          </template>

          <div v-if="turn.code" class="code-block">
            <div class="code-head">
              <span class="section-title">
                生成的策略代码
                <el-tag v-if="turn.validated" size="small" type="success" effect="plain">校验通过</el-tag>
              </span>
              <div class="code-actions">
                <el-button link size="small" @click="copyCode(turn)">复制</el-button>
                <el-button v-if="turn.strategyId" link size="small" @click="openStrategy(turn)">策略面板</el-button>
                <el-button v-if="turn.strategyId" link size="small" @click="runBacktestAgain(turn)">
                  回测中心
                </el-button>
                <el-button v-if="turn.result?.runId" link size="small" type="primary" @click="openReport(turn)">
                  查看回测报告
                </el-button>
              </div>
            </div>
            <pre class="code mono">{{ turn.code }}</pre>
            <div v-if="turn.paramSpecs.length" class="params">
              <el-tag v-for="spec in turn.paramSpecs" :key="spec.name" size="small" effect="plain">
                {{ spec.label || spec.name }} = {{ spec.default }}
              </el-tag>
            </div>
          </div>
        </el-card>
      </div>
        </div>

        <el-card shadow="never" class="composer">
          <div class="composer-box">
            <el-input
              v-model="question"
              type="textarea"
              resize="none"
              :autosize="{ minRows: 2, maxRows: 6 }"
              placeholder="例如：用 RSI 做 EURUSD 小时级反转策略，超卖买入、回到中位卖出，帮我回测近 500 根 K 线"
              @keydown.enter.exact.prevent="send()"
            />
            <el-button
              class="send-btn"
              type="primary"
              circle
              :loading="store.running"
              :disabled="!question.trim()"
              title="发送（Enter）"
              @click="send()"
            >
              <el-icon v-if="!store.running"><Promotion /></el-icon>
            </el-button>
          </div>
          <div class="composer-actions">
            <span class="muted">Enter 发送 · Shift+Enter 换行 · 自动回测并保存为策略</span>
            <span class="muted">{{ store.turns.length }} 轮对话</span>
          </div>
        </el-card>
      </div>
    </div>
  </div>
</template>

<style scoped>
.agent {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
  height: calc(100dvh - 88px);
}

.config {
  flex: 0 0 auto;
}

.workbench {
  flex: 1 1 auto;
  display: flex;
  gap: 1px;
  min-height: 0;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.history {
  flex: 0 0 auto;
  width: 240px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

@media (max-width: 980px) {
  .agent {
    height: auto;
    min-height: calc(100dvh - 88px);
  }

  .workbench {
    flex-direction: column;
  }

  .history {
    width: 100%;
    max-height: 190px;
  }
}

.history :deep(.el-card__body) {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 8px;
}

.history-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.history-list {
  flex: 1 1 auto;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
}

.history-item {
  padding: 8px 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  cursor: pointer;
  transition:
    border-color var(--qp-duration-fast) var(--qp-ease-out),
    background-color var(--qp-duration-fast) var(--qp-ease-out);
}

.history-item:hover {
  border-color: var(--qp-accent-border);
  background: var(--qp-panel-2);
}

.history-item.active {
  border-color: var(--qp-accent-border);
  background: var(--qp-accent-bg);
}

.history-title {
  font-size: 12px;
  color: var(--qp-text);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.history-preview {
  margin-top: 4px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.history-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted);
}

.history-time {
  margin-left: auto;
}

.history-delete {
  padding: 0;
  height: auto;
  color: var(--qp-muted-2);
}

.history-delete:hover {
  color: var(--el-color-danger);
}

.main {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--qp-border);
}

.config-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.status-block {
  max-width: 640px;
}

.status-hint {
  font-size: 12px;
  color: var(--qp-muted);
  line-height: 1.6;
  margin: 4px 0 0 24px;
}

.status-alert {
  margin-top: 10px;
}

.link {
  color: var(--qp-accent-text);
  cursor: pointer;
}

.context {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.prompts {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 8px;
}

.prompt {
  cursor: pointer;
  max-width: 100%;
}

.prompt:hover {
  border-color: var(--qp-accent-border);
  color: var(--qp-accent-text);
}

.chat {
  flex: 1 1 auto;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--qp-panel);
  padding-right: 4px;
}

.turn {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.bubble.user {
  align-self: flex-end;
  max-width: 76%;
  padding: 10px 14px;
  border-radius: var(--qp-radius-lg);
  background: var(--qp-accent-bg);
  border: 1px solid var(--qp-accent-border);
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble.assistant {
  align-self: stretch;
}

.progress {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}

.progress-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--qp-muted);
  min-width: 0;
}

.progress-icon {
  font-size: 12px;
}

.progress-icon.active {
  color: var(--qp-accent-text);
}

.progress-label {
  color: var(--qp-text-2);
  flex: 0 0 auto;
}

.progress-detail {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.inline-alert {
  margin-bottom: 8px;
}

.thinking {
  max-height: 180px;
  overflow: auto;
  margin: 0 0 10px;
  padding: 10px 12px;
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
  border: 1px solid var(--qp-border);
  font-size: var(--qp-font-caption);
  line-height: 1.6;
  color: var(--qp-muted);
  white-space: pre-wrap;
}

.answer {
  font-size: 13px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
  margin-bottom: 12px;
}

.result-head,
.code-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.muted {
  font-size: 12px;
  color: var(--qp-muted);
}

.metric-grid {
  margin-top: 10px;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
}

.chart {
  margin-top: 14px;
}

.code-block {
  margin-top: 14px;
}

.code-actions {
  display: flex;
  gap: 8px;
}

.code {
  max-height: 320px;
  overflow: auto;
  margin: 8px 0 0;
  padding: 12px 14px;
  border-radius: var(--qp-radius);
  background: var(--qp-panel-3);
  border: 1px solid var(--qp-border);
  font-size: 12px;
  line-height: 1.6;
  white-space: pre;
}

.params {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
}

.composer {
  border: 0;
  border-radius: 0;
  box-shadow: none;
  flex: 0 0 auto;
}

.composer-box {
  position: relative;
}

.composer-box :deep(.el-textarea__inner) {
  padding: 10px 56px 10px 12px;
  font-size: 14px;
  line-height: 1.7;
}

.send-btn {
  position: absolute;
  right: 10px;
  bottom: 10px;
  width: 32px;
  height: 32px;
  padding: 0;
}

.composer-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-top: 10px;
}
</style>
