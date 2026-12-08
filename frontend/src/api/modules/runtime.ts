import { request, toFailure } from '../http'
import { rejectOfflineWrite, withFallback } from '../fallback'
import type {
  LiveTradingStatus,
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

export const runtimeApi = {
  summary: () => request<SimulationSummary>({ url: '/runtime/summary' }),

  simulations: (includeSuperseded = false) =>
    request<SimulationAccount[]>({
      url: '/runtime/simulations',
      params: { include_superseded: includeSuperseded },
    }),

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
    request<SimulationPosition[]>({ url: `/runtime/simulations/${id}/positions` }),

  orders: (id: number, params: { status?: string; symbol?: string; limit?: number } = {}) =>
    request<SimulationOrder[]>({ url: `/runtime/simulations/${id}/orders`, params }),

  signals: (
    id: number,
    params: { changed_only?: boolean; symbol?: string; limit?: number } = {},
  ) =>
    request<SimulationSignal[]>({
      url: `/runtime/simulations/${id}/signals`,
      params,
    }),

  pushSignal: (
    id: number,
    slot: 'morning' | 'close' | 'night' = 'close',
    evaluate = false,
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
    request<SimulationPnlAnalysis>({
      url: `/runtime/simulations/${id}/pnl`,
      params: { interval },
    }),

  kline: (
    id: number,
    params: { symbol?: string; period?: Period; limit?: number } = {},
  ) =>
    request<SimulationKlineResponse>({
      url: `/runtime/simulations/${id}/kline`,
      params,
    }),

  logs: (id: number, limit = 200) =>
    request<SimulationLog[]>({ url: `/runtime/simulations/${id}/logs`, params: { limit } }),

  liveStatus: () =>
    withFallback(
      () => request<LiveTradingStatus>({ url: '/runtime/live/status' }),
      () => ({ available: false, status: 'offline', reason: '后端不可用' }),
    ),
}
