import { defineStore } from 'pinia'
import { backtestApi } from '@/api'
import type {
  BacktestJob,
  BacktestRequest,
  BacktestResult,
  BacktestRunSummary,
  MarketKey,
} from '@/types'

export interface BacktestListQuery {
  strategy_id?: number
  market?: MarketKey
  status?: string
  keyword?: string
  page?: number
  page_size?: number
  sort_by?: 'created_at' | 'total_return' | 'live_status'
  sort_order?: 'asc' | 'desc'
}

let historyRequestId = 0
let resultRequestId = 0

interface BacktestState {
  form: BacktestRequest
  running: boolean
  job: BacktestJob | null
  jobs: BacktestJob[]
  result: BacktestResult | null
  history: BacktestRunSummary[]
  historyTotal: number
  loadingHistory: boolean
  loadingJobs: boolean
  query: BacktestListQuery
  error: string
}

export const useBacktestStore = defineStore('backtest', {
  state: (): BacktestState => ({
    form: {
      market: 'a_share',
      symbol: '000001',
      period: '1d',
      bars: 500,
      initial_capital: 1_000_000,
      commission_rate: 0.0003,
      min_commission: 5,
      slippage_bps: 1,
      stamp_duty: 0.0005,
      position_pct: 0.95,
      allow_short: false,
      engine: 'domestic',
      params: {},
    },
    running: false,
    job: null,
    jobs: [],
    result: null,
    history: [],
    historyTotal: 0,
    loadingHistory: false,
    loadingJobs: false,
    query: { page: 1, page_size: 20 },
    error: '',
  }),
  actions: {
    setForm(patch: Partial<BacktestRequest>) {
      this.form = { ...this.form, ...patch }
    },
    async run(payload?: Partial<BacktestRequest>, priority = 0) {
      this.running = true
      this.error = ''
      this.job = null
      try {
        const merged = { ...this.form, ...payload }
        this.form = merged
        let job: BacktestJob
        try {
          job = await backtestApi.submit(merged, priority)
        } catch (error) {
          const failure = error as { offline?: boolean; status?: number }
          if (!failure?.offline && failure?.status !== 404) throw error
          // 兼容离线演示和尚未升级到任务队列的旧后端。
          this.job = null
          this.result = await backtestApi.run(merged)
          return this.result
        }
        this.job = job
        while (job.status === 'queued' || job.status === 'running') {
          await new Promise((resolve) => window.setTimeout(resolve, 800))
          job = await backtestApi.job(job.job_id)
          this.job = job
        }
        if (job.status === 'cancelled') throw new Error('回测任务已取消')
        if (job.status === 'failed' || !job.run_id) {
          throw new Error(job.error || '回测任务失败')
        }
        this.result = await backtestApi.detail(job.run_id)
        return this.result
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
        throw error
      } finally {
        this.running = false
      }
    },
    async cancelJob(jobId?: string) {
      const target = jobId ?? this.job?.job_id
      if (!target) return null
      const job = await backtestApi.cancel(target)
      if (this.job?.job_id === target) this.job = job
      this.jobs = this.jobs.map((item) => (item.job_id === target ? job : item))
      return job
    },
    async loadJobs() {
      this.loadingJobs = true
      try {
        this.jobs = await backtestApi.jobs(30)
        return this.jobs
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
        this.jobs = []
        return this.jobs
      } finally {
        this.loadingJobs = false
      }
    },
    /** 回测列表（回测中心用）。返回当前页，便于调用方读取 total。 */
    async loadHistory(patch: BacktestListQuery = {}) {
      this.query = { ...this.query, ...patch }
      const requestId = ++historyRequestId
      this.loadingHistory = true
      try {
        const page = await backtestApi.list(this.query)
        if (requestId !== historyRequestId) return null
        this.history = page.items
        this.historyTotal = page.total
        this.error = ''
        return page
      } catch (error) {
        if (requestId !== historyRequestId) return null
        this.error = (error as { message?: string }).message ?? String(error)
        this.history = []
        this.historyTotal = 0
        return null
      } finally {
        if (requestId === historyRequestId) this.loadingHistory = false
      }
    },
    async loadResult(runId: number) {
      const requestId = ++resultRequestId
      const result = await backtestApi.detail(runId)
      if (requestId === resultRequestId) this.result = result
      return result
    },
  },
})
