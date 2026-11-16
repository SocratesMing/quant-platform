import { connectivity, isOffline, request, toFailure, type ApiFailure } from './http'
import {
  MARKETS,
  catalog,
  mockBacktest,
  mockKline,
  mockOrderbook,
  mockQuote,
  mockStrategyApi,
  searchCatalog,
} from './mock'
import type {
  AgentChatRequest,
  AgentSessionDetail,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  AshareBreadth,
  AshareFundFlowDetail,
  AshareIndexConstituents,
  AshareIndexDetail,
  AshareOverview,
  AshareSectorDetail,
  AshareStockDetail,
  BacktestRequest,
  BacktestJob,
  BacktestResult,
  BacktestRunSummary,
  FactorBacktestRequest,
  FactorDefinition,
  FactorDefinitionPayload,
  FactorPreview,
  FactorPreviewRequest,
  IngestRequest,
  IngestResponse,
  KlineResponse,
  MarketInfo,
  MarketKey,
  MarketSentiment,
  MarketSentimentItem,
  OrderBookResponse,
  ParamSpec,
  Period,
  ProviderOverview,
  QuoteSnapshot,
  SettingsTestResult,
  SettingsTestTarget,
  SettingsView,
  SimulationAccount,
  SimulationLog,
  SimulationOrder,
  SimulationPnlAnalysis,
  SimulationPosition,
  SimulationSignal,
  SimulationPublishRequest,
  SimulationPublishResponse,
  SimulationSummary,
  StoreOverview,
  StrategyDetail,
  StrategyAnalyzeResponse,
  StrategyFileContent,
  StrategyRead,
  StrategyTemplate,
  SymbolInfo,
  SystemInfo,
  SymbolStats,
  SyncJob,
  SyncStatus,
  WatchGroup,
  WatchItem,
  WatchQuote,
  WorkspaceOpenResult,
  StrategyWorkspace,
  LiveTradingStatus,
} from '@/types'

/**
 * 后端不可达时自动降级到 mock；业务错误（4xx）正常抛出。
 *
 * 离线不是终点：每隔 `OFFLINE_RETRY_MS` 会放行一次真实请求，
 * 后端恢复后由响应拦截器自动切回在线，无需整页刷新。
 */
async function withFallback<T>(call: () => Promise<T>, fallback: () => T | Promise<T>): Promise<T> {
  if (isOffline() && !connectivity.canRetry()) return await fallback()
  try {
    return await call()
  } catch (error) {
    const failure = error as ApiFailure
    if (failure?.offline) return await fallback()
    throw error
  }
}

function rejectOfflineWrite(message: string): never {
  throw { message: `${message}（后端不可用）`, offline: true } satisfies ApiFailure
}

export const marketApi = {
  listMarkets: () => withFallback(() => request<MarketInfo[]>({ url: '/markets' }), () => MARKETS),

  searchSymbols: (keyword: string, market?: MarketKey, limit = 20) =>
    withFallback(
      () =>
        request<SymbolInfo[]>({
          url: '/markets/search',
          params: { keyword, market, limit },
        }),
      () => searchCatalog(keyword, market, limit),
    ),

  symbols: (market: MarketKey, keyword = '', limit = 50) =>
    withFallback(
      () => request<SymbolInfo[]>({ url: `/markets/${market}/symbols`, params: { keyword, limit } }),
      () => (keyword ? searchCatalog(keyword, market, limit) : catalog(market).slice(0, limit)),
    ),

  kline: (params: {
    market: MarketKey
    symbol: string
    period?: Period
    limit?: number
    start?: string | null
    end?: string | null
    adjust?: string
  }) =>
    withFallback(
      () => request<KlineResponse>({ url: `/markets/${params.market}/kline`, params }),
      () => mockKline(params.market, params.symbol, params.period ?? '1d', params.limit ?? 500),
    ),

  quote: (market: MarketKey, symbol: string) =>
    withFallback(
      () => request<QuoteSnapshot>({ url: `/markets/${market}/quote`, params: { symbol } }),
      () => mockQuote(market, symbol),
    ),

  quotes: (market: MarketKey, symbols: string[]) =>
    withFallback(
      () =>
        request<QuoteSnapshot[]>({
          url: `/markets/${market}/quotes`,
          params: { symbols: symbols.join(',') },
          paramsSerializer: {
            indexes: null,
          },
        }),
      () => symbols.map((symbol) => mockQuote(market, symbol)),
    ),

  orderbook: (market: MarketKey, symbol: string, depth = 5) =>
    withFallback(
      () => request<OrderBookResponse>({ url: `/markets/${market}/orderbook`, params: { symbol, depth } }),
      () => mockOrderbook(market, symbol, depth),
    ),

  snapshot: (market: MarketKey, limit = 5) =>
    withFallback(
      () => request<{ market: string; count: number; quotes: QuoteSnapshot[] }>({
        url: `/markets/${market}/snapshot`,
        params: { limit },
      }),
      () => ({
        market,
        count: limit,
        quotes: catalog(market)
          .slice(0, limit)
          .map((item) => mockQuote(market, item.symbol)),
      }),
    ),

  /**
   * 市场情绪与资金概览（行情中心主面板）。
   * 后端会把「全市场口径 / 采样口径」写在 `scope` 里，前端按它显示提示。
   */
  sentiment: (market: MarketKey, limit = 10) =>
    withFallback(
      () =>
        request<MarketSentiment>({
          url: `/markets/${market}/sentiment`,
          params: { limit },
          timeout: 120_000,
        }),
      () => {
        const items: MarketSentimentItem[] = catalog(market).map((item) => {
          const quote = mockQuote(market, item.symbol)
          return {
            symbol: item.symbol,
            name: item.name,
            price: quote.price,
            change_pct: quote.change_pct,
            amount: quote.amount,
            volume: quote.volume,
            industry: item.industry,
            market,
          }
        })
        const ranked = [...items].sort((a, b) => b.change_pct - a.change_pct)
        const up = items.filter((item) => item.change_pct > 0).length
        const down = items.filter((item) => item.change_pct < 0).length
        return {
          market,
          name: MARKETS.find((entry) => entry.key === market)?.name ?? market,
          as_of: new Date().toISOString(),
          source: 'offline',
          scope: 'sample' as const,
          scope_note: '离线演示模式：仅内置样例品种，不代表全市场',
          sample_size: items.length,
          threshold: 5,
          breadth: {
            total: items.length,
            up,
            down,
            flat: items.length - up - down,
            up_ratio: items.length ? Number(((up / items.length) * 100).toFixed(2)) : 0,
            avg_change_pct: items.length
              ? Number((items.reduce((sum, item) => sum + item.change_pct, 0) / items.length).toFixed(4))
              : null,
            limit_up: ranked.filter((item) => item.change_pct >= 5).length,
            limit_down: ranked.filter((item) => item.change_pct <= -5).length,
            activity_ratio: null,
            real_change_pct: null,
          },
          capital: {
            amount: items.reduce((sum, item) => sum + item.amount, 0),
            volume: items.reduce((sum, item) => sum + item.volume, 0),
            net_inflow: null,
            net_inflow_pct: null,
            net_inflow_source: '',
            net_inflow_note: '离线演示模式暂无主力资金口径',
            amount_top: [...items].sort((a, b) => b.amount - a.amount).slice(0, limit),
          },
          top_gainers: ranked.filter((item) => item.change_pct > 0).slice(0, limit),
          top_losers: [...ranked].reverse().filter((item) => item.change_pct < 0).slice(0, limit),
          sectors: [],
          note: '离线演示模式：使用内置样例数据',
          errors: { offline: '离线演示模式使用内置样例数据' },
        }
      },
    ),
}

export const strategyApi = {
  templates: () =>
    withFallback(() => request<StrategyTemplate[]>({ url: '/strategies/templates' }), () => mockStrategyApi.templates()),

  list: (params: {
    keyword?: string
    market?: MarketKey
    status?: string
    include_archived?: boolean
    page?: number
    page_size?: number
  } = {}) =>
    withFallback(
      () =>
        request<{ total: number; page: number; page_size: number; items: StrategyRead[] }>({
          url: '/strategies',
          params: { ...params, status: params.status },
        }),
      () => mockStrategyApi.list(params),
    ),

  detail: (id: number) =>
    withFallback(() => request<StrategyDetail>({ url: `/strategies/${id}` }), () => mockStrategyApi.detail(id)),

  create: (payload: {
    name: string
    description?: string
    template?: string | null
    code?: string | null
    symbol?: string
    tags?: string[]
  }) =>
    withFallback(
      () => request<StrategyDetail>({ url: '/strategies', method: 'POST', data: payload }),
      () => rejectOfflineWrite('离线模式无法创建策略'),
    ),

  update: (id: number, payload: Record<string, unknown>) =>
    withFallback(
      () => request<StrategyDetail>({ url: `/strategies/${id}`, method: 'PATCH', data: payload }),
      () => rejectOfflineWrite('离线模式无法修改策略'),
    ),

  remove: (id: number) =>
    withFallback(
      () => request<void>({ url: `/strategies/${id}`, method: 'DELETE' }),
      () => rejectOfflineWrite('离线模式无法删除策略'),
    ),

  saveVersion: (id: number, payload: { code: string; params?: Record<string, unknown>; note?: string }) =>
    withFallback(
      () => request<StrategyDetail>({ url: `/strategies/${id}/versions`, method: 'POST', data: payload }),
      () => rejectOfflineWrite('离线模式无法保存策略版本'),
    ),

  versions: (id: number) =>
    withFallback(
      () => request<StrategyDetail['versions']>({ url: `/strategies/${id}/versions` }),
      () => mockStrategyApi.detail(id).versions,
    ),

  rollback: (id: number, versionNo: number) =>
    withFallback(
      () => request<StrategyDetail>({ url: `/strategies/${id}/versions/${versionNo}/rollback`, method: 'POST' }),
      () => rejectOfflineWrite('离线模式无法回滚策略版本'),
    ),

  action: (id: number, action: 'start' | 'stop' | 'archive' | 'restore') =>
    withFallback(
      () => request<StrategyDetail>({ url: `/strategies/${id}/actions/${action}`, method: 'POST' }),
      () => rejectOfflineWrite('离线模式无法变更策略状态'),
    ),

  debug: (
    id: number,
    payload: {
      code?: string
      params?: Record<string, unknown>
      market?: MarketKey
      symbol?: string
      period?: Period
      limit?: number
      preview_bars?: number
      persist?: boolean
    },
  ) =>
    withFallback(
      () => request<DebugResultLike>({ url: `/strategies/${id}/debug`, method: 'POST', data: payload }),
      () => {
        if (payload.persist) return rejectOfflineWrite('离线模式无法保存调试版本')
        return mockStrategyApi.debug(id, payload)
      },
    ),

  validate: (code: string) =>
    withFallback(
      () => request<ParamSpec[]>({ url: '/strategies/validate', method: 'POST', data: { code } }),
      () => mockStrategyApi.validate(code),
    ),

  analyze: (code: string) =>
    withFallback(
      () =>
        request<StrategyAnalyzeResponse>({
          url: '/strategies/analyze',
          method: 'POST',
          data: { code },
        }),
      () => {
        try {
          return {
            ok: true,
            diagnostics: [],
            param_specs: mockStrategyApi.validate(code),
            definitions: ['AkQuantStrategy', 'evaluate_signals'],
          } satisfies StrategyAnalyzeResponse
        } catch (error) {
          return {
            ok: false,
            diagnostics: [
              {
                line: 1,
                column: 1,
                severity: 'error',
                source: 'offline',
                code: 'mock-contract',
                message: (error as { message?: string }).message ?? String(error),
              },
            ],
            param_specs: [],
            definitions: [],
          } satisfies StrategyAnalyzeResponse
        }
      },
    ),

  /** 策略工作目录（策略面板左侧目录树） */
  workspace: (id: number) =>
    request<StrategyWorkspace>({ url: `/strategies/${id}/workspace` }),

  workspaceFile: (id: number, path: string) =>
    request<StrategyFileContent>({
      url: `/strategies/${id}/workspace/file`,
      params: { path },
    }),

  saveWorkspaceFile: (id: number, payload: { path: string; content: string; note?: string }) =>
    request<StrategyFileContent>({
      url: `/strategies/${id}/workspace/file`,
      method: 'PUT',
      data: payload,
    }),

  openWorkspace: (id: number, payload: { editor?: string; path?: string } = {}) =>
    request<WorkspaceOpenResult>({
      url: `/strategies/${id}/workspace/open`,
      method: 'POST',
      data: payload,
    }),
}

type DebugResultLike = Awaited<ReturnType<typeof mockStrategyApi.debug>>

export const factorApi = {
  list: () =>
    withFallback(
      () => request<FactorDefinition[]>({ url: '/factors' }),
      () => [],
    ),

  create: (payload: FactorDefinitionPayload) =>
    withFallback(
      () => request<FactorDefinition>({ url: '/factors', method: 'POST', data: payload }),
      () => rejectOfflineWrite('离线模式无法创建因子'),
    ),

  update: (id: number, payload: FactorDefinitionPayload) =>
    withFallback(
      () =>
        request<FactorDefinition>({
          url: `/factors/${id}`,
          method: 'PUT',
          data: payload,
        }),
      () => rejectOfflineWrite('离线模式无法保存因子'),
    ),

  remove: (id: number) =>
    withFallback(
      () => request<void>({ url: `/factors/${id}`, method: 'DELETE' }),
      () => rejectOfflineWrite('离线模式无法删除因子'),
    ),

  preview: (id: number, payload: FactorPreviewRequest = {}) =>
    withFallback(
      () =>
        request<FactorPreview>({
          url: `/factors/${id}/preview`,
          method: 'POST',
          data: payload,
          timeout: 180_000,
        }),
      () => rejectOfflineWrite('离线模式无法计算因子'),
    ),

  backtest: (id: number, payload: FactorBacktestRequest = {}) =>
    withFallback(
      () =>
        request<BacktestResult>({
          url: `/factors/${id}/backtest`,
          method: 'POST',
          data: payload,
          timeout: 240_000,
        }),
      () => rejectOfflineWrite('离线模式无法回测因子'),
    ),
}

export const backtestApi = {
  submit: (payload: BacktestRequest, priority = 0) =>
    withFallback(
      () =>
        request<BacktestJob>({
          url: '/backtests/jobs',
          method: 'POST',
          data: payload,
          params: { priority },
        }),
      () => {
        throw toFailure(new Error('离线模式无法提交回测任务'))
      },
    ),

  job: (jobId: string) =>
    withFallback(
      () => request<BacktestJob>({ url: `/backtests/jobs/${jobId}` }),
      () => {
        throw toFailure(new Error('离线模式无法查询回测任务'))
      },
    ),

  jobs: (limit = 30) =>
    withFallback(
      () => request<BacktestJob[]>({ url: '/backtests/jobs', params: { limit } }),
      () => [],
    ),

  cancel: (jobId: string) =>
    withFallback(
      () => request<BacktestJob>({ url: `/backtests/jobs/${jobId}/cancel`, method: 'POST' }),
      () => {
        throw toFailure(new Error('离线模式无法取消回测任务'))
      },
    ),

  run: (payload: BacktestRequest) =>
    withFallback(
      () => request<BacktestResult>({ url: '/backtests', method: 'POST', data: payload, timeout: 120_000 }),
      () => mockBacktest(payload),
    ),

  list: (
    params: {
      strategy_id?: number
      factor_id?: number
      market?: MarketKey
      status?: string
      keyword?: string
      page?: number
      page_size?: number
    } = {},
  ) =>
    withFallback(
      () =>
        request<{ total: number; page: number; page_size: number; items: BacktestRunSummary[] }>({
          url: '/backtests',
          params,
        }),
      () => ({
        total: 0,
        page: params.page ?? 1,
        page_size: params.page_size ?? 20,
        items: [] as BacktestRunSummary[],
      }),
    ),

  detail: (runId: number) =>
    withFallback(() => request<BacktestResult>({ url: `/backtests/${runId}` }), () => {
      throw toFailure(new Error('离线模式下无法读取历史回测'))
    }),

  remove: (runId: number) =>
    withFallback(
      () => request<void>({ url: `/backtests/${runId}`, method: 'DELETE' }),
      () => rejectOfflineWrite('离线模式无法删除回测记录'),
    ),

  publishSimulation: (runId: number, payload: SimulationPublishRequest) =>
    withFallback(
      () =>
        request<SimulationPublishResponse>({
          url: `/backtests/${runId}/publish-simulation`,
          method: 'POST',
          data: payload,
        }),
      () => rejectOfflineWrite('离线模式无法发布仿真策略'),
    ),
}

const EMPTY_SIMULATION_SUMMARY: SimulationSummary = {
  total: 0,
  running: 0,
  stopped: 0,
  error: 0,
  total_notional: 0,
  total_equity: 0,
  realized_pnl: 0,
  unrealized_pnl: 0,
  total_pnl: 0,
  position_count: 0,
  order_count: 0,
  signal_count: 0,
  last_run_at: null,
}

export const runtimeApi = {
  summary: () =>
    withFallback(
      () => request<SimulationSummary>({ url: '/runtime/summary' }),
      () => EMPTY_SIMULATION_SUMMARY,
    ),

  simulations: (includeSuperseded = false) =>
    withFallback(
      () =>
        request<SimulationAccount[]>({
          url: '/runtime/simulations',
          params: { include_superseded: includeSuperseded },
        }),
      () => [],
    ),

  simulation: (id: number) =>
    withFallback(
      () => request<SimulationAccount>({ url: `/runtime/simulations/${id}` }),
      () => {
        throw toFailure(new Error('离线模式无法读取仿真账户'))
      },
    ),

  start: (id: number) =>
    withFallback(
      () => request<SimulationAccount>({ url: `/runtime/simulations/${id}/start`, method: 'POST' }),
      () => rejectOfflineWrite('离线模式无法启动仿真'),
    ),

  stop: (id: number) =>
    withFallback(
      () => request<SimulationAccount>({ url: `/runtime/simulations/${id}/stop`, method: 'POST' }),
      () => rejectOfflineWrite('离线模式无法停止仿真'),
    ),

  runOnce: (id: number) =>
    withFallback(
      () =>
        request<SimulationAccount>({
          url: `/runtime/simulations/${id}/run-once`,
          method: 'POST',
          timeout: 180_000,
        }),
      () => rejectOfflineWrite('离线模式无法执行仿真'),
    ),

  reconfigure: (id: number, payload: SimulationPublishRequest) =>
    withFallback(
      () =>
        request<SimulationPublishResponse>({
          url: `/runtime/simulations/${id}/configuration`,
          method: 'PUT',
          data: payload,
        }),
      () => rejectOfflineWrite('离线模式无法重新发布仿真'),
    ),

  positions: (id: number) =>
    withFallback(
      () => request<SimulationPosition[]>({ url: `/runtime/simulations/${id}/positions` }),
      () => [],
    ),

  orders: (id: number, params: { status?: string; symbol?: string; limit?: number } = {}) =>
    withFallback(
      () => request<SimulationOrder[]>({ url: `/runtime/simulations/${id}/orders`, params }),
      () => [],
    ),

  signals: (
    id: number,
    params: { changed_only?: boolean; symbol?: string; limit?: number } = {},
  ) =>
    withFallback(
      () =>
        request<SimulationSignal[]>({
          url: `/runtime/simulations/${id}/signals`,
          params,
        }),
      () => [],
    ),

  pnl: (id: number) =>
    withFallback(
      () => request<SimulationPnlAnalysis>({ url: `/runtime/simulations/${id}/pnl` }),
      () => ({
        account_id: id,
        start: '',
        end: '',
        points: [],
        total_return: 0,
        max_drawdown: 0,
        realized_pnl: 0,
        unrealized_pnl: 0,
        total_fees: 0,
        current_exposure: 0,
        gross_exposure: 0,
        net_exposure: 0,
        winning_positions: 0,
        losing_positions: 0,
      }),
    ),

  logs: (id: number, limit = 200) =>
    withFallback(
      () => request<SimulationLog[]>({ url: `/runtime/simulations/${id}/logs`, params: { limit } }),
      () => [],
    ),

  liveStatus: () =>
    withFallback(
      () => request<LiveTradingStatus>({ url: '/runtime/live/status' }),
      () => ({ available: false, status: 'offline', reason: '后端不可用' }),
    ),
}

export const systemApi = {
  info: () =>
    withFallback(() => request<SystemInfo>({ url: '/system/info' }), () => ({
      app: 'Quant Research Platform',
      version: '0.1.0(离线)',
      data_mode: 'mock',
      adapters: Object.fromEntries(MARKETS.map((item) => [item.key, '离线演示'])),
      markets: MARKETS.map((item) => item.key),
      engines: {
        portfolio: { available: true, description: 'A股多标的轮动组合引擎' },
        domestic: { available: true, description: 'A 股/期货国内规则事件引擎' },
        fast: { available: true, description: '前端内置 JS 向量化引擎' },
        nautilus: { available: false, description: '需连接后端并安装可选依赖' },
      },
      defaults: { initial_capital: 1_000_000, commission_rate: 0.0003, slippage_bps: 1, risk_free_rate: 0.02 },
      cache: {},
      active_engine: 'domestic',
    })),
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

const EMPTY_SYMBOL_STATS: SymbolStats = {
  total: 0,
  markets: {},
  file: '',
  size_bytes: 0,
  updated_at: '',
  refresh_hours: 24,
  stale: true,
  market_status: {},
  last_error: '',
}

export const symbolApi = {
  stats: () =>
    withFallback(() => request<SymbolStats>({ url: '/symbols/stats' }), () => EMPTY_SYMBOL_STATS),

  search: (keyword: string, market?: MarketKey, limit = 30) =>
    withFallback(
      () => request<SymbolInfo[]>({ url: '/symbols/search', params: { keyword, market, limit } }),
      () => (keyword ? searchCatalog(keyword, market, limit) : []),
    ),

  refresh: () =>
    withFallback(
      () =>
        request<{
          total: number
          markets: Record<string, number>
          market_status: SymbolStats['market_status']
          updated_at: string
        }>({
          url: '/symbols/refresh',
          method: 'POST',
          timeout: 600_000,
        }),
      () => ({ total: 0, markets: {}, market_status: {}, updated_at: '' }),
    ),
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

export const ashareApi = {
  overview: (params: { limit_up_limit?: number; sector_limit?: number } = {}) =>
    withFallback(
      () => request<AshareOverview>({ url: '/ashare/overview', params, timeout: 120_000 }),
      () => ({
        as_of: '',
        indices: [],
        limit_up: { count: 0, items: [] },
        limit_down: { count: 0, items: [] },
        activity: {},
        fund_flow: {},
        sectors: { flow: [], industry: [], concept: [] },
        errors: { offline: '离线演示模式无法获取 A 股市场全景的实时数据' },
      }),
    ),

  /** 指数详情：快照 + 日线历史。 */
  indexDetail: (code: string, limit = 500) =>
    withFallback(
      () => request<AshareIndexDetail>({ url: `/ashare/index/${code}`, params: { limit }, timeout: 120_000 }),
      () => ({
        as_of: '',
        code,
        symbol: code,
        name: code,
        quote: null,
        bars: [],
        source: 'offline',
        errors: { offline: '离线演示模式无法获取指数详情' },
      }),
    ),

  /** 板块详情：板块概况 + 成分股。 */
  sectorDetail: (params: { code?: string; name?: string; limit?: number }) =>
    withFallback(
      () =>
        request<AshareSectorDetail>({
          url: '/ashare/sector',
          params: { code: params.code ?? '', name: params.name ?? '', limit: params.limit ?? 200 },
          timeout: 120_000,
        }),
      () => ({
        as_of: '',
        code: params.code ?? '',
        name: params.name ?? '',
        indicator: '',
        change_pct: 0,
        change: 0,
        amount: 0,
        leader: '',
        leader_symbol: '',
        leader_pct: 0,
        total_count: 0,
        up_count: 0,
        down_count: 0,
        members: [],
        source: 'offline',
        errors: { offline: '离线演示模式无法获取板块详情' },
      }),
    ),

  /** 涨跌分布详情：活跃度 + 涨停 / 跌停股池。 */
  breadth: (limit = 200) =>
    withFallback(
      () => request<AshareBreadth>({ url: '/ashare/breadth', params: { limit }, timeout: 120_000 }),
      () => ({
        as_of: '',
        activity: {},
        limit_up: { count: 0, items: [] },
        limit_down: { count: 0, items: [] },
        errors: { offline: '离线演示模式无法获取涨跌分布' },
      }),
    ),

  /** 资金流详情：最新明细 + 历史序列。 */
  fundFlow: (days = 30) =>
    withFallback(
      () => request<AshareFundFlowDetail>({ url: '/ashare/fund-flow', params: { days }, timeout: 120_000 }),
      () => ({
        as_of: '',
        latest: {},
        history: [],
        errors: { offline: '离线演示模式无法获取资金流明细' },
      }),
    ),

  /** 个股详情：公司简况 + 财务信息 + 资金流入流出。 */
  stockDetail: (symbol: string) =>
    withFallback(
      () => request<AshareStockDetail>({ url: `/ashare/stock/${symbol}`, timeout: 120_000 }),
      () => ({
        as_of: '',
        symbol,
        name: symbol,
        market: 'a_share',
        profile: null,
        financial: null,
        fund_flow: null,
        errors: { offline: '离线演示模式无法获取个股公司资料与财务数据' },
      }),
    ),

  /** 指数成分股：权重 + 近 5 / 10 日涨跌幅（科创50 等中证口径指数）。 */
  indexConstituents: (code: string, limit = 0) =>
    withFallback(
      () =>
        request<AshareIndexConstituents>({
          url: `/ashare/index/${code}/constituents`,
          params: { limit },
          timeout: 120_000,
        }),
      () => ({
        as_of: '',
        code,
        name: code,
        trade_date: '',
        total: 0,
        has_weight: false,
        weight_sum: null,
        up_count: 0,
        down_count: 0,
        flat_count: 0,
        change_cap: 0,
        members: [],
        source: 'offline',
        errors: { offline: '离线演示模式无法获取指数成分股' },
      }),
    ),
}

export const agentApi = {
  status: () => request<AgentStatus>({ url: '/agent/status' }),

  /** 历史会话列表（最近更新的在前） */
  sessions: (limit = 40) =>
    withFallback(
      () => request<AgentSessionSummary[]>({ url: '/agent/sessions', params: { limit } }),
      () => [],
    ),

  /** 单个会话的完整多轮记录 */
  sessionDetail: (id: number) =>
    request<AgentSessionDetail>({ url: `/agent/sessions/${id}` }),

  removeSession: (id: number) =>
    request<{ ok: boolean }>({ url: `/agent/sessions/${id}`, method: 'DELETE' }),

  clearSessions: () => request<{ removed: number }>({ url: '/agent/sessions', method: 'DELETE' }),

  /**
   * 以 SSE 方式消费「问答 -> 生成策略 -> 回测」的全过程。
   * axios 不便处理流式响应，这里直接用 fetch + ReadableStream。
   */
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

const EMPTY_STORE: StoreOverview = {
  enabled: false,
  write_through: false,
  stats: {
    enabled: false,
    root: '',
    series: 0,
    rows: 0,
    size_bytes: 0,
    markets: [],
    adjustments: {},
    updated_at: '',
  },
  series: [],
}

export const dataApi = {
  store: () => withFallback(() => request<StoreOverview>({ url: '/data/store' }), () => EMPTY_STORE),

  providers: () =>
    withFallback(
      () => request<ProviderOverview>({ url: '/data/providers' }),
      () => ({
        data_mode: 'mock',
        store_enabled: false,
        history_start_date: '',
        providers: ['akshare', 'fuyao', 'oanda', 'polygon', 'ib'].map((key) => ({
          key,
          available: false,
          reason: '离线演示模式未连接后端',
          markets: [],
        })),
        markets: [],
      }),
    ),

  ingest: (payload: IngestRequest) =>
    withFallback(
      () =>
        request<IngestResponse>({
          url: '/data/store/ingest',
          method: 'POST',
          data: payload,
          timeout: 600_000,
        }),
      () => {
        throw { message: '离线演示模式无法下载历史数据，请先启动后端', offline: true }
      },
    ),

  clear: (params: { market?: MarketKey; symbol?: string; adjust?: 'none' | 'qfq' | 'hfq' } = {}) =>
    withFallback(
      () => request<{ removed: number; stats: StoreOverview['stats'] }>({ url: '/data/store', method: 'DELETE', params }),
      () => ({ removed: 0, stats: EMPTY_STORE.stats }),
    ),
}

export { connectivity, isOffline, probeBackend } from './http'
