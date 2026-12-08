import { request, toFailure } from '../http'
import { loadMock, rejectOfflineWrite, withFallback } from '../fallback'
import type { mockStrategyApi } from '../mock'
import type {
  BacktestJob,
  BacktestRequest,
  BacktestResult,
  BacktestRunSummary,
  FactorBacktestRequest,
  FactorDefinition,
  FactorDefinitionPayload,
  FactorPreview,
  FactorPreviewRequest,
  MarketKey,
  ParamSpec,
  Period,
  SimulationPublishRequest,
  SimulationPublishResponse,
  StrategyAnalyzeResponse,
  StrategyDetail,
  StrategyFileContent,
  StrategyRead,
  StrategyTemplate,
  StrategyWorkspace,
  WorkspaceOpenResult,
} from '@/types'

type DebugResultLike = Awaited<ReturnType<typeof mockStrategyApi.debug>>

export const strategyApi = {
  templates: () =>
    withFallback(
      () => request<StrategyTemplate[]>({ url: '/strategies/templates' }),
      async () => (await loadMock()).mockStrategyApi.templates(),
    ),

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
      async () => (await loadMock()).mockStrategyApi.list(params),
    ),

  detail: (id: number) =>
    withFallback(
      () => request<StrategyDetail>({ url: `/strategies/${id}` }),
      async () => (await loadMock()).mockStrategyApi.detail(id),
    ),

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
      async () => (await loadMock()).mockStrategyApi.detail(id).versions,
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
      async () => {
        if (payload.persist) return rejectOfflineWrite('离线模式无法保存调试版本')
        return (await loadMock()).mockStrategyApi.debug(id, payload)
      },
    ),

  validate: (code: string) =>
    withFallback(
      () => request<ParamSpec[]>({ url: '/strategies/validate', method: 'POST', data: { code } }),
      async () => (await loadMock()).mockStrategyApi.validate(code),
    ),

  analyze: (code: string) =>
    withFallback(
      () =>
        request<StrategyAnalyzeResponse>({
          url: '/strategies/analyze',
          method: 'POST',
          data: { code },
        }),
      async () => {
        const mock = await loadMock()
        try {
          return {
            ok: true,
            diagnostics: [],
            param_specs: mock.mockStrategyApi.validate(code),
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
      async () => (await loadMock()).mockBacktest(payload),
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
      sort_by?: 'created_at' | 'total_return' | 'live_status'
      sort_order?: 'asc' | 'desc'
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
