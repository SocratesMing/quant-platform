import { defineStore } from 'pinia'
import { marketApi } from '@/api'
import type {
  KlineResponse,
  MarketInfo,
  MarketKey,
  OrderBookResponse,
  Period,
  QuoteSnapshot,
  SymbolInfo,
} from '@/types'

interface MarketState {
  markets: MarketInfo[]
  activeMarket: MarketKey
  period: Period
  adjust: string
  symbol: string
  symbols: SymbolInfo[]
  kline: KlineResponse | null
  quote: QuoteSnapshot | null
  orderbook: OrderBookResponse | null
  watchlist: QuoteSnapshot[]
  loading: boolean
  error: string
  lastUpdated: string
}

export const useMarketStore = defineStore('market', {
  state: (): MarketState => ({
    markets: [],
    activeMarket: 'a_share',
    period: '1d',
    adjust: 'qfq',
    // 默认展示平安银行；A 股行情中心不再默认展示贵州茅台（600519）
    symbol: '000001',
    symbols: [],
    kline: null,
    quote: null,
    orderbook: null,
    watchlist: [],
    loading: false,
    error: '',
    lastUpdated: '',
  }),
  getters: {
    activeMarketInfo: (state) => state.markets.find((item) => item.key === state.activeMarket) ?? null,
    availablePeriods: (state): Period[] =>
      state.markets.find((item) => item.key === state.activeMarket)?.periods ?? ['1d'],
  },
  actions: {
    async loadMarkets() {
      this.markets = await marketApi.listMarkets()
      const current = this.markets.find((item) => item.key === this.activeMarket)
      if (current && !current.periods.includes(this.period)) {
        this.period = current.periods.includes('1d') ? '1d' : current.periods[0]
      }
    },
    async selectMarket(market: MarketKey) {
      if (this.activeMarket === market) return
      this.activeMarket = market
      const info = this.markets.find((item) => item.key === market)
      this.symbol = info?.default_symbols[0] ?? this.symbol
      if (info && !info.periods.includes(this.period)) {
        this.period = info.periods.includes('1d') ? '1d' : info.periods[0]
      }
      this.kline = null
      this.quote = null
      this.orderbook = null
      // 行情中心只展示市场级情绪 / 资金，单标的行情由品种详情页自行取数
      await this.loadSymbols()
    },
    async selectSymbol(symbol: string) {
      this.symbol = symbol
      await this.loadAll()
    },
    async loadSymbols(keyword = '') {
      this.symbols = await marketApi.symbols(this.activeMarket, keyword, 60)
    },
    async loadAll() {
      this.loading = true
      this.error = ''
      try {
        const [kline, quote, orderbook, watchlist] = await Promise.all([
          marketApi.kline({
            market: this.activeMarket,
            symbol: this.symbol,
            period: this.period,
            limit: 500,
            adjust: this.adjust,
          }),
          marketApi.quote(this.activeMarket, this.symbol),
          marketApi.orderbook(this.activeMarket, this.symbol, 5),
          marketApi.quotes(
            this.activeMarket,
            (this.markets.find((item) => item.key === this.activeMarket)?.default_symbols ?? []).slice(0, 6),
          ),
        ])
        this.kline = kline
        this.quote = quote
        this.orderbook = orderbook
        this.watchlist = watchlist
        this.lastUpdated = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.loading = false
      }
    },
    async refreshQuote() {
      try {
        const [quote, orderbook] = await Promise.all([
          marketApi.quote(this.activeMarket, this.symbol),
          marketApi.orderbook(this.activeMarket, this.symbol, 5),
        ])
        this.quote = quote
        this.orderbook = orderbook
        this.lastUpdated = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      } catch {
        /* 静默失败，避免打断用户操作 */
      }
    },
    async reloadKline() {
      this.kline = await marketApi.kline({
        market: this.activeMarket,
        symbol: this.symbol,
        period: this.period,
        limit: 500,
        adjust: this.adjust,
      })
    },
  },
})
