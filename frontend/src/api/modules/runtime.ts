import { request, toFailure } from '../http'
import { rejectOfflineWrite, withFallback } from '../fallback'
import type {
  LiveTradingStatus,
  MarketKey,
  Period,
  SimulationAccount,
  SimulationKlineResponse,
  SimulationLog,
  SimulationOrder,
  SimulationPnlAnalysis,
  SimulationPosition,
  SimulationPublishRequest,
  SimulationPublishResponse,
  SimulationSignal,
  SimulationSignalPushResult,
  SimulationSignalPushUpdate,
  SimulationSummary,
} from '@/types'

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

  updateSignalPush: (id: number, payload: SimulationSignalPushUpdate) =>
    withFallback(
      () =>
        request<SimulationAccount>({
          url: `/runtime/simulations/${id}/signal-push`,
          method: 'PATCH',
          data: payload,
        }),
      () => rejectOfflineWrite('离线模式无法修改信号发送开关'),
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

  pushSignal: (
    id: number,
    slot: 'morning' | 'close' | 'night' = 'close',
    evaluate = true,
  ) =>
    withFallback(
      () =>
        request<SimulationSignalPushResult>({
          url: `/runtime/simulations/${id}/push-signal`,
          method: 'POST',
          params: { slot, evaluate },
          timeout: 180_000,
        }),
      () => rejectOfflineWrite('离线模式无法推送仿真信号'),
    ),

  pnl: (id: number, interval: 'daily' | 'hourly' = 'daily') =>
    withFallback(
      () =>
        request<SimulationPnlAnalysis>({
          url: `/runtime/simulations/${id}/pnl`,
          params: { interval },
        }),
      () => ({
        account_id: id,
        interval,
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

  kline: (
    id: number,
    params: { symbol?: string; period?: Period; limit?: number } = {},
  ) =>
    withFallback(
      () =>
        request<SimulationKlineResponse>({
          url: `/runtime/simulations/${id}/kline`,
          params,
        }),
      () => ({
        account_id: id,
        market: 'a_share' as MarketKey,
        symbol: params.symbol ?? '',
        name: params.symbol ?? '',
        period: params.period ?? '1d',
        adjust: 'none',
        source: 'offline',
        bars: [],
        markers: [],
        symbols: [],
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
