import { defineStore } from 'pinia'
import { agentApi } from '@/api'
import { isAbortError } from '@/utils/agentView'
import type {
  AgentChatRequest,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  BacktestMetrics,
  EquityPoint,
  MarketKey,
  ParamSpec,
  Period,
  TradeRecord,
} from '@/types'

export interface ProgressItem {
  kind: 'stage' | 'tool'
  label: string
  detail: string
  active: boolean
}

export interface QaResult {
  runId: number | null
  status: string
  engine: string
  market: MarketKey | ''
  symbol: string
  period: Period | ''
  durationMs: number
  metrics: BacktestMetrics | null
  equity: EquityPoint[]
  trades: TradeRecord[]
  logs: string[]
  error: string | null
}

export interface QaTurn {
  id: number
  question: string
  status: 'running' | 'done' | 'error'
  progress: ProgressItem[]
  tokens: string
  message: string
  mode: string
  warnings: string[]
  error: string
  code: string
  validated: boolean
  paramSpecs: ParamSpec[]
  strategyId: number | null
  strategyName: string
  result: QaResult | null
  createdAt: string
}

let turnSeq = 0
let activeChat: AbortController | null = null

/** 把后端落库的 payload（下划线字段）还原成前端 QaTurn */
export function turnFromRecord(seq: number, payload: Record<string, any>): QaTurn {
  const raw = (payload.result ?? null) as Record<string, any> | null
  const result = raw ? emptyResult() : null
  if (result && raw) {
    result.runId = raw.run_id ?? null
    result.status = raw.status ?? ''
    result.engine = raw.engine ?? ''
    result.market = raw.market ?? ''
    result.symbol = raw.symbol ?? ''
    result.period = raw.period ?? ''
    result.durationMs = raw.duration_ms ?? 0
    result.metrics = raw.metrics ?? null
    result.equity = raw.equity_curve ?? []
    result.trades = raw.trades ?? []
    result.logs = raw.logs ?? []
    result.error = raw.error ?? null
  }
  return {
    id: seq,
    question: payload.question ?? '',
    status: payload.status === 'running' ? 'done' : (payload.status ?? 'done'),
    progress: [],
    tokens: '',
    message: payload.message ?? '',
    mode: payload.mode ?? '',
    warnings: payload.warnings ?? [],
    error: payload.error ?? '',
    code: payload.code ?? '',
    validated: Boolean(payload.validated),
    paramSpecs: payload.param_specs ?? [],
    strategyId: payload.strategy_id ?? null,
    strategyName: payload.strategy_name ?? '',
    result,
    createdAt: payload.created_at ?? '',
  }
}

function emptyResult(): QaResult {
  return {
    runId: null,
    status: '',
    engine: '',
    market: '',
    symbol: '',
    period: '',
    durationMs: 0,
    metrics: null,
    equity: [],
    trades: [],
    logs: [],
    error: null,
  }
}

export const useAgentStore = defineStore('agent', {
  state: () => ({
    status: null as AgentStatus | null,
    turns: [] as QaTurn[],
    running: false,
    threadId: '' as string,
    error: '' as string,
    /** 历史会话列表（来自后端 qa_sessions） */
    sessions: [] as AgentSessionSummary[],
    activeSessionId: null as number | null,
    historyLoading: false,
  }),
  getters: {
    lastTurn(state): QaTurn | null {
      return state.turns.length ? state.turns[state.turns.length - 1] : null
    },
  },
  actions: {
    async loadStatus() {
      try {
        this.status = await agentApi.status()
        this.error = ''
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      }
    },
    reset() {
      // 「新建会话」：只清空当前视图，历史会话仍保留在列表里
      this.turns = []
      this.threadId = ''
      this.activeSessionId = null
    },
    async loadSessions() {
      this.historyLoading = true
      try {
        this.sessions = await agentApi.sessions()
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.historyLoading = false
      }
    },
    async openSession(id: number) {
      const detail = await agentApi.sessionDetail(id)
      this.turns = detail.turns.map((turn) => turnFromRecord(turn.seq, turn.payload ?? {}))
      this.threadId = detail.thread_id
      this.activeSessionId = detail.id
      this.error = ''
      return detail
    },
    async deleteSession(id: number) {
      await agentApi.removeSession(id)
      if (this.activeSessionId === id) this.reset()
      await this.loadSessions()
    },
    async clearSessions() {
      const cleared = await agentApi.clearSessions()
      this.reset()
      await this.loadSessions()
      return cleared.removed
    },
    /** 一轮问答结束后刷新历史列表，并把当前 thread 标记为选中 */
    async syncActiveSession() {
      await this.loadSessions()
      const matched = this.sessions.find((session) => session.thread_id === this.threadId)
      this.activeSessionId = matched ? matched.id : null
    },
    async ask(payload: AgentChatRequest) {
      if (this.running) return
      const controller = new AbortController()
      activeChat = controller
      turnSeq += 1
      const index = this.turns.length
      this.turns.push({
        id: turnSeq,
        question: payload.message,
        status: 'running',
        progress: [],
        tokens: '',
        message: '',
        mode: '',
        warnings: [],
        error: '',
        code: '',
        validated: false,
        paramSpecs: [],
        strategyId: null,
        strategyName: '',
        result: null,
        createdAt: new Date().toISOString(),
      })
      this.running = true
      try {
        await agentApi.chat(
          { ...payload, thread_id: payload.thread_id || this.threadId || undefined },
          (event) => this.applyEvent(index, event),
          controller.signal,
        )
        if (this.turns[index].status === 'running') {
          this.turns[index].status = this.turns[index].error ? 'error' : 'done'
        }
      } catch (error) {
        const turn = this.turns[index]
        if (isAbortError(error)) {
          this.settle(turn)
          turn.status = 'done'
          if (!turn.warnings.includes('已停止生成')) turn.warnings.push('已停止生成')
        } else {
          turn.status = 'error'
          turn.error = (error as { message?: string }).message ?? String(error)
        }
      } finally {
        if (activeChat === controller) activeChat = null
        this.running = false
        try {
          if (this.threadId) await this.syncActiveSession()
        } catch {
          // 历史列表刷新失败不影响本轮问答结果
        }
      }
    },
    stop() {
      if (!this.running) return
      const turn = this.lastTurn
      activeChat?.abort()
      if (turn?.status === 'running') {
        this.settle(turn)
        turn.status = 'done'
        if (!turn.warnings.includes('已停止生成')) turn.warnings.push('已停止生成')
      }
      this.running = false
    },
    applyEvent(index: number, event: AgentStreamEvent) {
      const turn = this.turns[index]
      if (!turn) return
      switch (event.type) {
        case 'session':
          if (event.thread_id) this.threadId = event.thread_id
          break
        case 'stage':
          this.settle(turn)
          turn.progress.push({
            kind: 'stage',
            label: event.label ?? event.stage ?? '',
            detail: '',
            active: true,
          })
          break
        case 'tool': {
          const name = event.tool ?? 'tool'
          const existing = [...turn.progress].reverse().find((item) => item.kind === 'tool' && item.label === name && item.active)
          if (event.status === 'start') {
            turn.progress.push({ kind: 'tool', label: name, detail: event.detail ?? '', active: true })
          } else if (existing) {
            existing.active = false
            existing.detail = event.detail ?? existing.detail
          } else {
            turn.progress.push({ kind: 'tool', label: name, detail: event.detail ?? '', active: false })
          }
          break
        }
        case 'token':
          turn.tokens += event.text ?? ''
          break
        case 'code':
          turn.code = event.code ?? ''
          turn.validated = Boolean(event.validated)
          turn.paramSpecs = event.param_specs ?? []
          if (!turn.validated && event.message) turn.error = event.message
          break
        case 'strategy':
          turn.strategyId = event.id ?? null
          turn.strategyName = event.name ?? ''
          break
        case 'backtest': {
          const result = emptyResult()
          result.runId = event.run_id ?? null
          result.status = event.status ?? ''
          result.engine = event.engine ?? ''
          result.market = event.market ?? ''
          result.symbol = event.symbol ?? ''
          result.period = event.period ?? ''
          result.durationMs = event.duration_ms ?? 0
          result.metrics = event.metrics ?? null
          result.equity = event.equity_curve ?? []
          result.trades = event.trades ?? []
          result.logs = event.logs ?? []
          result.error = event.error ?? null
          turn.result = result
          break
        }
        case 'message':
          turn.message = event.content ?? ''
          turn.mode = event.mode ?? ''
          break
        case 'warning':
          if (event.message) turn.warnings.push(event.message)
          break
        case 'error':
          turn.error = event.message ?? '问答失败'
          break
        case 'done':
          this.settle(turn)
          turn.status = turn.error ? 'error' : 'done'
          break
      }
    },
    settle(turn: QaTurn) {
      turn.progress.forEach((item) => {
        item.active = false
      })
    },
  },
})
