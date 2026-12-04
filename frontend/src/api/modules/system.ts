import { request, toFailure } from '../http'
import { loadMock, rejectOfflineWrite, withFallback } from '../fallback'
import type {
  AgentChatRequest,
  AgentSessionDetail,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  LocalReadResult,
  LocalSignalList,
  LocalUnreadState,
  MarketKey,
  SettingsTestResult,
  SettingsTestTarget,
  SettingsView,
  SyncJob,
  SyncStatus,
  SystemDiagnostics,
  SystemInfo,
  WatchGroup,
  WatchItem,
  WatchQuote,
} from '@/types'
import { isAbortError } from '@/utils/agentView'

export const systemApi = {
  info: () =>
    withFallback(
      () => request<SystemInfo>({ url: '/system/info' }),
      async () => {
        const mock = await loadMock()
        return {
          app: 'Quant Research Platform',
          version: '0.1.0(离线)',
          data_mode: 'mock',
          adapters: Object.fromEntries(mock.MARKETS.map((item) => [item.key, '离线演示'])),
          markets: mock.MARKETS.map((item) => item.key),
          engines: {
            portfolio: { available: true, description: 'A股多标的轮动组合引擎' },
            domestic: { available: true, description: 'A 股/期货国内规则事件引擎' },
            fast: { available: true, description: '前端内置 JS 向量化引擎' },
            nautilus: { available: false, description: '需连接后端并安装可选依赖' },
          },
          defaults: { initial_capital: 1_000_000, commission_rate: 0.0003, slippage_bps: 1, risk_free_rate: 0.02 },
          cache: {},
          active_engine: 'domestic',
        }
      },
    ),

  diagnostics: () =>
    request<SystemDiagnostics>({ url: '/system/diagnostics' }),
}

export const settingsApi = {
  read: () => request<SettingsView>({ url: '/settings' }),

  update: (payload: { values?: Record<string, unknown>; clear?: string[] }) =>
    request<SettingsView>({ url: '/settings', method: 'PUT', data: payload }),

  test: (target: SettingsTestTarget, extra: { market?: string; symbol?: string } = {}) =>
    request<SettingsTestResult>({
      url: '/settings/test',
      method: 'POST',
      data: { target, ...extra },
      timeout: 60_000,
    }),
}

export const signalBoxApi = {
  list: (params: { limit?: number; before_id?: number } = {}) =>
    request<LocalSignalList>({ url: '/notifications/local', params }),

  unread: () => request<LocalUnreadState>({ url: '/notifications/local/unread' }),

  read: (payload: { ids?: number[]; all?: boolean }) =>
    request<LocalReadResult>({ url: '/notifications/local/read', method: 'POST', data: payload }),
}

export const watchlistApi = {
  list: () => withFallback(() => request<WatchGroup[]>({ url: '/watchlist' }), () => []),

  quotes: () =>
    withFallback(() => request<WatchQuote[]>({ url: '/watchlist/quotes', timeout: 90_000 }), () => []),

  add: (payload: { market: MarketKey; symbol: string; name?: string; note?: string }) =>
    withFallback(
      () => request<WatchItem>({ url: '/watchlist', method: 'POST', data: payload }),
      () => {
        throw toFailure(new Error('离线演示模式无法写入自选'))
      },
    ),

  remove: (market: MarketKey, symbol: string) =>
    withFallback(
      () => request<void>({ url: `/watchlist/${market}/${symbol}`, method: 'DELETE' }),
      () => rejectOfflineWrite('离线模式无法修改自选'),
    ),
}

const EMPTY_SYNC: SyncStatus = {
  running: false,
  runs: 0,
  last_reason: '',
  last_started: '',
  last_finished: '',
  last_error: '',
  last_result: {},
  enabled: false,
  interval_minutes: 60,
  on_startup: false,
  markets: [],
  data_mode: 'mock',
  next_run_at: '',
  active_job_id: '',
}

const EMPTY_JOB: SyncJob = {
  job_id: 'offline',
  reason: 'manual',
  force: false,
  status: 'skipped',
  stage: 'skipped',
  total: 0,
  completed: 0,
  failed: 0,
  progress: 1,
  summary: { skipped: '离线演示模式' },
  error: '',
  duration_ms: 0,
  created_at: '',
  started_at: '',
  finished_at: '',
}

export const syncApi = {
  status: () => withFallback(() => request<SyncStatus>({ url: '/sync/status' }), () => EMPTY_SYNC),

  run: (force = false) =>
    withFallback(
      () => request<SyncJob>({ url: '/sync/run', method: 'POST', params: { force } }),
      () => EMPTY_JOB,
    ),

  job: (jobId: string) =>
    withFallback(
      () => request<SyncJob>({ url: `/sync/jobs/${jobId}` }),
      () => EMPTY_JOB,
    ),

  jobs: (limit = 20) =>
    withFallback(
      () => request<SyncJob[]>({ url: '/sync/jobs', params: { limit } }),
      () => [],
    ),
}

export const agentApi = {
  status: () => request<AgentStatus>({ url: '/agent/status' }),

  sessions: (limit = 40) =>
    withFallback(
      () => request<AgentSessionSummary[]>({ url: '/agent/sessions', params: { limit } }),
      () => [],
    ),

  sessionDetail: (id: number) =>
    request<AgentSessionDetail>({ url: `/agent/sessions/${id}` }),

  removeSession: (id: number) =>
    request<{ ok: boolean }>({ url: `/agent/sessions/${id}`, method: 'DELETE' }),

  clearSessions: () => request<{ removed: number }>({ url: '/agent/sessions', method: 'DELETE' }),

  chat: async (
    payload: AgentChatRequest,
    onEvent: (event: AgentStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> => {
    let response: Response
    try {
      response = await fetch('/api/v1/agent/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal,
      })
    } catch (error) {
      if (isAbortError(error)) throw error
      throw toFailure(error)
    }

    if (!response.ok || !response.body) {
      let detail = ''
      try {
        detail = await response.text()
      } catch {
        detail = ''
      }
      throw toFailure(new Error(detail || `问答接口返回 ${response.status}`))
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let index = buffer.indexOf('\n\n')
      while (index >= 0) {
        const block = buffer.slice(0, index)
        buffer = buffer.slice(index + 2)
        for (const line of block.split('\n')) {
          if (!line.startsWith('data: ')) continue
          try {
            onEvent(JSON.parse(line.slice(6)) as AgentStreamEvent)
          } catch {
            // 忽略无法解析的心跳 / 片段
          }
        }
        index = buffer.indexOf('\n\n')
      }
    }
  },
}
