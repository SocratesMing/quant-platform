import { defineStore } from 'pinia'
import { strategyApi } from '@/api'
import type { MarketKey, StrategyDetail, StrategyRead, StrategyTemplate } from '@/types'

interface StrategyState {
  templates: StrategyTemplate[]
  items: StrategyRead[]
  total: number
  current: StrategyDetail | null
  loading: boolean
  error: string
  filters: {
    keyword: string
    market: MarketKey | ''
    status: string
    includeArchived: boolean
  }
}

export const useStrategyStore = defineStore('strategy', {
  state: (): StrategyState => ({
    templates: [],
    items: [],
    total: 0,
    current: null,
    loading: false,
    error: '',
    filters: { keyword: '', market: '', status: '', includeArchived: false },
  }),
  actions: {
    async loadTemplates() {
      if (!this.templates.length) this.templates = await strategyApi.templates()
    },
    async loadList() {
      this.loading = true
      try {
        const page = await strategyApi.list({
          keyword: this.filters.keyword || undefined,
          market: this.filters.market || undefined,
          status: this.filters.status || undefined,
          include_archived: this.filters.includeArchived,
        })
        this.items = page.items
        this.total = page.total
        this.error = ''
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.loading = false
      }
    },
    async loadDetail(id: number) {
      this.loading = true
      try {
        this.current = await strategyApi.detail(id)
        this.error = ''
        return this.current
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
        throw error
      } finally {
        this.loading = false
      }
    },
    async create(payload: Parameters<typeof strategyApi.create>[0]) {
      const created = await strategyApi.create(payload)
      await this.loadList()
      return created
    },
    async saveVersion(id: number, payload: { code: string; params?: Record<string, unknown>; note?: string }) {
      this.current = await strategyApi.saveVersion(id, payload)
      await this.loadList()
      return this.current
    },
    async action(id: number, action: 'start' | 'stop' | 'archive' | 'restore') {
      this.current = await strategyApi.action(id, action)
      await this.loadList()
      return this.current
    },
    async rollback(id: number, versionNo: number) {
      this.current = await strategyApi.rollback(id, versionNo)
      return this.current
    },
    async remove(id: number) {
      await strategyApi.remove(id)
      if (this.current?.id === id) this.current = null
      await this.loadList()
    },
    async toggleArchive(item: StrategyRead) {
      await this.action(item.id, item.archived ? 'restore' : 'archive')
    },
  },
})
