<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import AgentComposer from '@/components/agent/AgentComposer.vue'
import AgentSessionSidebar from '@/components/agent/AgentSessionSidebar.vue'
import AgentTurnPanel from '@/components/agent/AgentTurnPanel.vue'
import { useAgentStore, type QaTurn } from '@/stores/agent'
import { shouldFollowLatest } from '@/utils/agentView'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { AgentSessionSummary, MarketKey, Period } from '@/types'

const router = useRouter()
const store = useAgentStore()

const question = ref('')
const market = ref<MarketKey>('a_share')
const symbol = ref('000001')
const period = ref<Period>('1d')
const bars = ref(500)
const scroller = ref<HTMLElement | null>(null)
const followLatest = ref(true)
const showJumpToLatest = ref(false)
const mobileHistoryOpen = ref(false)
const supportedMarkets = new Set<MarketKey>([
  'a_share',
  'futures',
  'metals',
  'forex',
  'us_stock',
  'hk_stock',
])
const supportedPeriods = new Set<Period>(['5m', '15m', '60m', '1d', '1w'])
let releasePageRefresh: (() => void) | null = null

const quickPrompts = [
  {
    title: '双均线趋势',
    scope: 'A 股 · 日线',
    description: '用快慢均线判断趋势，并自动核对参数和回测结果。',
    prompt: '用双均线做一个趋势策略，标的 000001，日线，快线 5 慢线 20',
  },
  {
    title: 'RSI 反转',
    scope: 'EURUSD · 60 分钟',
    description: '超卖买入、回到中位退出，只做多并测试最近行情。',
    prompt: '写一个 RSI 超卖反转策略，用于 EURUSD 60 分钟线，只做多',
  },
  {
    title: '通道突破',
    scope: '螺纹钢 · 日线',
    description: '20 日通道突破配合 ATR 止损，生成可回测策略。',
    prompt: '用 20 日通道突破 + ATR 止损做一个螺纹钢 RB0 日线策略',
  },
  {
    title: '动量轮动',
    scope: 'AAPL · 日线',
    description: '根据 20 日动量形成单标的轮动与持有规则。',
    prompt: '用动量轮动做一个 AAPL 日线策略，动量窗口 20 天',
  },
]

const status = computed(() => store.status)
const modelTone = computed(() => (status.value?.configured ? 'ready' : 'fallback'))
const modelLabel = computed(() => {
  if (!status.value) return '正在读取模型状态'
  return status.value.configured
    ? `${status.value.provider_label} · ${status.value.model}`
    : '内置规则兜底'
})

async function scrollToLatest(force = false) {
  await nextTick()
  const el = scroller.value
  if (!el) return
  if (!force && !followLatest.value) return
  el.scrollTop = el.scrollHeight
  followLatest.value = true
  showJumpToLatest.value = false
}

function onChatScroll() {
  const el = scroller.value
  if (!el) return
  followLatest.value = shouldFollowLatest(el.scrollTop, el.scrollHeight, el.clientHeight)
  showJumpToLatest.value = !followLatest.value
}

watch(
  () =>
    store.turns
      .map((turn) => `${turn.progress.length}:${turn.tokens.length}:${turn.message.length}:${turn.code.length}`)
      .join('|'),
  () => {
    if (followLatest.value) void scrollToLatest(true)
  },
)

async function send(text?: string) {
  const message = (text ?? question.value).trim()
  if (!message) return
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请稍候')
    return
  }
  question.value = ''
  followLatest.value = true
  await scrollToLatest(true)
  await store.ask({
    message,
    market: market.value,
    symbol: symbol.value || null,
    period: period.value,
    bars: bars.value,
  })
  await scrollToLatest(true)
}

function stopGeneration() {
  store.stop()
  ElMessage.info('已停止生成')
}

async function refreshAgentData(): Promise<void> {
  await Promise.all([store.loadStatus(), store.loadSessions()])
  if (store.error) throw new Error(store.error)
}

async function copyCode(turn: QaTurn) {
  try {
    await navigator.clipboard.writeText(turn.code)
    ElMessage.success('策略代码已复制')
  } catch {
    ElMessage.error('复制失败，请展开代码后手动复制')
  }
}

function openStrategy(turn: QaTurn) {
  if (!turn.strategyId) return
  void router.push(`/strategies/${turn.strategyId}/panel`)
}

function openBacktest(turn: QaTurn) {
  if (!turn.strategyId) return
  void router.push({ path: '/backtests', query: { strategy_id: String(turn.strategyId) } })
}

function openReport(turn: QaTurn) {
  const runId = turn.result?.runId
  if (!runId) return
  void router.push({ name: 'backtest-report', params: { id: runId } })
}

async function newSession() {
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请先停止')
    return
  }
  store.reset()
  mobileHistoryOpen.value = false
  followLatest.value = true
  await scrollToLatest(true)
}

async function openSession(session: AgentSessionSummary) {
  if (store.running) {
    ElMessage.warning('上一轮还在生成中，请先停止')
    return
  }
  if (store.activeSessionId === session.id && store.turns.length) {
    mobileHistoryOpen.value = false
    return
  }
  try {
    const detail = await store.openSession(session.id)
    if (supportedMarkets.has(detail.market as MarketKey)) market.value = detail.market as MarketKey
    if (detail.symbol) symbol.value = detail.symbol
    if (supportedPeriods.has(detail.period as Period)) period.value = detail.period as Period
    mobileHistoryOpen.value = false
    await scrollToLatest(true)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '读取会话失败')
  }
}

async function removeSession(session: AgentSessionSummary) {
  try {
    await ElMessageBox.confirm(
      `删除会话「${session.title || '新的会话'}」后无法恢复。`,
      '删除历史会话',
      {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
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
    await ElMessageBox.confirm('清空后所有问答历史（含生成的策略记录）都会被删除。', '清空历史会话', {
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
  releasePageRefresh = registerPageRefresh(refreshAgentData)
  await store.loadStatus()
  if (status.value?.default_bars) bars.value = status.value.default_bars
  await store.loadSessions()
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="agent-page">
    <header class="agent-masthead">
      <div class="agent-identity">
        <span class="agent-mark" aria-hidden="true">
          <el-icon><MagicStick /></el-icon>
        </span>
        <div>
          <h1>策略研究助手</h1>
          <p>把研究假设变成可校验、可回测、可继续迭代的策略代码</p>
        </div>
      </div>

      <div class="agent-status-actions">
        <span class="model-state" :class="modelTone">
          <i />
          {{ modelLabel }}
        </span>
        <span v-if="status" class="framework-state">
          {{ status.framework }} {{ status.framework_version }}
        </span>
        <el-button v-if="status && !status.configured" type="primary" plain @click="router.push('/settings')">
          配置模型
        </el-button>
        <el-button class="mobile-history-button" @click="mobileHistoryOpen = true">
          <el-icon><ChatLineSquare /></el-icon>
          历史
        </el-button>
        <el-button @click="newSession">
          <el-icon><Plus /></el-icon>
          新建
        </el-button>
      </div>
    </header>

    <el-alert
      v-if="status && !status.configured"
      class="model-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="status.hint || '未配置大模型，当前使用内置规则模板生成策略'"
    />
    <el-alert
      v-if="store.error"
      class="agent-error"
      type="error"
      :closable="false"
      show-icon
      :title="store.error"
    >
      <el-button size="small" @click="refreshAgentData">重试</el-button>
    </el-alert>

    <div class="agent-body">
      <button
        v-if="mobileHistoryOpen"
        type="button"
        class="history-backdrop"
        aria-label="关闭历史会话"
        @click="mobileHistoryOpen = false"
      />
      <AgentSessionSidebar
        :class="{ open: mobileHistoryOpen }"
        :sessions="store.sessions"
        :active-id="store.activeSessionId"
        :loading="store.historyLoading"
        @open="openSession"
        @remove="removeSession"
        @clear="clearHistory"
        @new-session="newSession"
        @close="mobileHistoryOpen = false"
      />

      <main class="agent-canvas">
        <div ref="scroller" class="conversation-scroller" @scroll.passive="onChatScroll">
          <section v-if="!store.turns.length" class="agent-welcome">
            <div class="welcome-copy">
              <h2>从研究问题开始，而不是从空白代码开始</h2>
              <p>
                描述市场、规则和风险约束。助手会补齐策略结构、校验代码，并在当前数据范围内自动回测。
              </p>
            </div>

            <div class="starter-grid">
              <button
                v-for="item in quickPrompts"
                :key="item.title"
                type="button"
                class="starter"
                @click="send(item.prompt)"
              >
                <span class="starter-scope">{{ item.scope }}</span>
                <strong>{{ item.title }}</strong>
                <span>{{ item.description }}</span>
              </button>
            </div>

            <div class="agent-capabilities">
              <span>工具调用可追踪</span>
              <span>策略代码自动校验</span>
              <span>回测结果可继续下钻</span>
            </div>
          </section>

          <AgentTurnPanel
            v-for="turn in store.turns"
            :key="turn.id"
            :turn="turn"
            @copy="copyCode"
            @open-strategy="openStrategy"
            @open-backtest="openBacktest"
            @open-report="openReport"
          />
        </div>

        <button
          v-if="showJumpToLatest"
          type="button"
          class="jump-latest"
          @click="scrollToLatest(true)"
        >
          <el-icon><Bottom /></el-icon>
          回到最新
        </button>

        <AgentComposer
          v-model:question="question"
          v-model:market="market"
          v-model:symbol="symbol"
          v-model:period="period"
          v-model:bars="bars"
          :running="store.running"
          :turn-count="store.turns.length"
          @send="send()"
          @stop="stopGeneration"
        />
      </main>
    </div>
  </div>
</template>

<style scoped>
.agent-page {
  display: flex;
  height: calc(100dvh - 88px);
  min-height: 540px;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.agent-masthead {
  display: flex;
  min-height: 58px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--qp-border);
  background:
    radial-gradient(circle at 12% -30%, color-mix(in srgb, var(--qp-accent) 13%, transparent), transparent 34%),
    var(--qp-panel);
}

.agent-identity {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 10px;
}

.agent-mark {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--qp-accent-border);
  border-radius: 10px;
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  font-size: 17px;
}

.agent-identity h1 {
  margin: 0;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.01em;
}

.agent-identity p {
  margin: 2px 0 0;
  overflow: hidden;
  color: var(--qp-muted);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-status-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
  flex-wrap: wrap;
}

.model-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 250px;
  padding: 4px 8px;
  border: 1px solid var(--qp-border);
  border-radius: 999px;
  color: var(--qp-text-2);
  font-size: 11px;
  white-space: nowrap;
}

.model-state i {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--qp-muted-2);
}

.model-state.ready i {
  background: var(--el-color-success);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--el-color-success) 13%, transparent);
}

.model-state.fallback {
  color: var(--el-color-warning);
}

.model-state.fallback i {
  background: var(--el-color-warning);
}

.framework-state {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: 10.5px;
}

.mobile-history-button {
  display: none;
}

.model-alert {
  flex: 0 0 auto;
  margin: 8px 12px 0;
}

.agent-error {
  flex: 0 0 auto;
  margin: 8px 12px 0;
}

.agent-body {
  position: relative;
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.agent-canvas {
  position: relative;
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  overflow: hidden;
}

.conversation-scroller {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  gap: 18px;
  overflow-y: auto;
  padding: 20px clamp(16px, 3vw, 40px) 24px;
  scroll-behavior: smooth;
  background:
    linear-gradient(90deg, color-mix(in srgb, var(--qp-border) 42%, transparent) 1px, transparent 1px) 0 0 / 48px 48px,
    linear-gradient(color-mix(in srgb, var(--qp-border) 30%, transparent) 1px, transparent 1px) 0 0 / 48px 48px,
    var(--qp-panel);
  background-attachment: local;
}

.conversation-scroller::-webkit-scrollbar {
  width: 8px;
}

.conversation-scroller::-webkit-scrollbar-thumb {
  border: 2px solid transparent;
  border-radius: 999px;
  background: var(--qp-border);
  background-clip: padding-box;
}

.agent-welcome {
  width: min(900px, 100%);
  margin: auto;
  padding: 16px 0 20px;
}

.welcome-copy {
  max-width: 660px;
  margin-bottom: 20px;
}

.welcome-copy h2 {
  max-width: 18ch;
  margin: 0;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: clamp(23px, 3vw, 34px);
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.18;
}

.welcome-copy p {
  max-width: 62ch;
  margin: 11px 0 0;
  color: var(--qp-muted);
  font-size: 12.5px;
  line-height: 1.75;
}

.starter-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.starter {
  display: grid;
  min-width: 0;
  gap: 5px;
  padding: 12px 13px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: color-mix(in srgb, var(--qp-panel) 88%, transparent);
  color: var(--qp-text-2);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color var(--qp-duration-fast) var(--qp-ease-out),
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    transform var(--qp-duration-fast) var(--qp-ease-out);
}

.starter:hover,
.starter:focus-visible {
  border-color: var(--qp-accent-border);
  background: var(--qp-panel);
  outline: none;
  transform: translateY(-1px);
}

.starter-scope {
  color: var(--qp-accent-text);
  font-family: var(--qp-font-mono);
  font-size: 10.5px;
}

.starter strong {
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 13px;
  font-weight: 600;
}

.starter > span:last-child {
  color: var(--qp-muted);
  font-size: 11.5px;
  line-height: 1.55;
}

.agent-capabilities {
  display: flex;
  gap: 16px;
  margin-top: 14px;
  flex-wrap: wrap;
  color: var(--qp-muted-2);
  font-size: 11px;
}

.jump-latest {
  position: absolute;
  right: 18px;
  bottom: 142px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 6px 10px;
  border: 1px solid var(--qp-border);
  border-radius: 999px;
  background: var(--qp-panel);
  color: var(--qp-text-2);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
  box-shadow: var(--qp-shadow);
}

.history-backdrop {
  display: none;
}

@media (max-width: 980px) {
  .agent-page {
    height: calc(100dvh - 104px);
  }

  .agent-identity p,
  .framework-state {
    display: none;
  }

  .mobile-history-button {
    display: inline-flex;
  }

  .history-backdrop {
    position: fixed;
    z-index: 29;
    display: block;
    inset: 64px 0 0;
    border: 0;
    background: rgba(0, 0, 0, 0.26);
    backdrop-filter: blur(2px);
  }
}

@media (max-width: 720px) {
  .agent-page {
    height: calc(100dvh - 120px);
    min-height: 500px;
    border-radius: 0;
  }

  .agent-masthead {
    align-items: flex-start;
    padding: 9px 10px;
  }

  .agent-mark {
    width: 30px;
    height: 30px;
  }

  .agent-identity h1 {
    font-size: 14px;
  }

  .agent-status-actions {
    gap: 4px;
  }

  .agent-status-actions :deep(.el-button) {
    padding-inline: 8px;
  }

  .model-state {
    max-width: 150px;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .conversation-scroller {
    padding: 14px 10px 18px;
  }

  .agent-welcome {
    padding-top: 8px;
  }

  .welcome-copy h2 {
    max-width: 16ch;
    font-size: 24px;
  }

  .starter-grid {
    grid-template-columns: 1fr;
  }

  .jump-latest {
    right: 12px;
    bottom: 158px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .conversation-scroller {
    scroll-behavior: auto;
  }

  .starter {
    transition: none;
  }
}
</style>
