import { defineStore } from 'pinia'
import { watchlistApi } from '@/api'
import type { MarketKey, WatchGroup, WatchItem, WatchQuote } from '@/types'

export interface WatchRow extends WatchItem {
  quote: WatchQuote | null
}

export interface WatchSection {
  market: MarketKey
  label: string
  rows: WatchRow[]
}

interface WatchlistState {
  groups: WatchGroup[]
  quotes: WatchQuote[]
  loading: boolean
  quotesLoading: boolean
  error: string
  updatedAt: string
}

export const useWatchlistStore = defineStore('watchlist', {
  state: (): WatchlistState => ({
    groups: [],
    quotes: [],
    loading: false,
    quotesLoading: false,
    error: '',
    updatedAt: '',
  }),
  getters: {
    total: (state) => state.groups.reduce((sum, group) => sum + group.items.length, 0),
    quoteIndex(state): Record<string, WatchQuote> {
      return Object.fromEntries(state.quotes.map((item) => [`${item.market}:${item.symbol}`, item]))
    },
    sections(): WatchSection[] {
      const index = this.quoteIndex
      return this.groups.map((group) => ({
        market: group.market,
        label: group.label,
        rows: group.items.map((item) => ({
          ...item,
          quote: index[`${item.market}:${item.symbol}`] ?? null,
        })),
      }))
    },
  },
  actions: {
    async load() {
      this.loading = true
      try {
        this.groups = await watchlistApi.list()
        this.error = ''
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.loading = false
      }
    },
    async refreshQuotes() {
      if (this.quotesLoading) return
      this.quotesLoading = true
      try {
        if (!this.total) {
          this.quotes = []
          return
        }
        this.quotes = await watchlistApi.quotes()
        this.updatedAt = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.quotesLoading = false
      }
    },
    async reload() {
      await this.load()
      await this.refreshQuotes()
    },
    async add(payload: { market: MarketKey; symbol: string; name?: string }) {
      await watchlistApi.add(payload)
      await this.reload()
    },
    async remove(market: MarketKey, symbol: string) {
      await watchlistApi.remove(market, symbol)
      await this.reload()
    },
  },
})
