import { defineStore } from 'pinia'
import { symbolApi, syncApi } from '@/api'
import type { SymbolStats, SyncJob, SyncStatus } from '@/types'

const TERMINAL_JOB_STATUSES = new Set<SyncJob['status']>([
  'success',
  'partial',
  'failed',
  'skipped',
  'cancelled',
])

interface SyncState {
  status: SyncStatus | null
  symbols: SymbolStats | null
  activeJob: SyncJob | null
  running: boolean
  refreshingSymbols: boolean
  error: string
}

export const useSyncStore = defineStore('sync', {
  state: (): SyncState => ({
    status: null,
    symbols: null,
    activeJob: null,
    running: false,
    refreshingSymbols: false,
    error: '',
  }),
  actions: {
    async load() {
      try {
        const [status, symbols] = await Promise.all([syncApi.status(), symbolApi.stats()])
        this.status = status
        this.symbols = symbols
        this.error = ''
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      }
    },
    async run(force = false) {
      this.running = true
      try {
        const job = await this.waitForCompletion(await syncApi.run(force))
        await this.load()
        return job
      } finally {
        this.running = false
      }
    },
    async follow(jobId: string) {
      if (this.running) return this.activeJob
      this.running = true
      try {
        const job = await this.waitForCompletion(await syncApi.job(jobId))
        await this.load()
        return job
      } finally {
        this.running = false
      }
    },
    async waitForCompletion(initial: SyncJob) {
      let job = initial
      this.activeJob = job
      while (!TERMINAL_JOB_STATUSES.has(job.status)) {
        await new Promise((resolve) => window.setTimeout(resolve, 1200))
        job = await syncApi.job(job.job_id)
        this.activeJob = job
      }
      return job
    },
    async refreshSymbols() {
      this.refreshingSymbols = true
      try {
        await symbolApi.refresh()
        await this.load()
      } finally {
        this.refreshingSymbols = false
      }
    },
  },
})
