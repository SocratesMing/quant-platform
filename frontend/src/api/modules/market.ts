import { request } from '../http'
import { loadMock, withFallback } from '../fallback'
import type {
  AshareBreadth,
  AshareFundFlowDetail,
  AshareIndexConstituents,
  AshareIndexDetail,
  AshareOverview,
  AshareSectorDetail,
  AshareStockDetail,
  BondYieldOverview,
  BondYieldHistory,
  FuturesCatalog,
  IngestRequest,
  IngestResponse,
  KlineResponse,
  MarketInfo,
  MarketKey,
  MarketSentiment,
  MarketSentimentItem,
  OrderBookResponse,
  Period,
  ProviderOverview,
  QuoteSnapshot,
  StoreOverview,
  SymbolInfo,
  SymbolStats,
} from '@/types'

function offlineBondYields(): BondYieldOverview {
  const tenors = [1, 2, 3, 5, 7, 10, 20, 30]
  const china = [1.18, 1.2, 1.21, 1.32, 1.41, 1.57, 2.03, 2.06]
  const us = [4.64, 4.74, 4.74, 4.76, 4.83, 4.93, 5.35, 5.31]
  const curve = (region: 'cn' | 'us', name: string, currency: string, values: number[]) => ({
    region,
    name,
    currency,
    as_of: '2026-11-30',
    previous_as_of: '2026-11-27',
    source: '离线示例数据',
    status: 'ready' as const,
    points: tenors.map((tenor, index) => ({
      tenor_years: tenor,
      label: `${tenor}Y`,
      yield_pct: values[index],
      previous_yield_pct: values[index],
      change_bps: 0,
    })),
    spread_2s10s_bps: Number(((values[5] - values[1]) * 100).toFixed(2)),
    error: '',
  })
  return {
    generated_at: new Date().toISOString(),
    tenors,
    curves: [
      curve('cn', '中国国债', 'CNY', china),
      curve('us', '美国国债', 'USD', us),
    ],
    warnings: ['当前为离线示例数据，不代表实时市场报价'],
  }
}

export const marketApi = {
  listMarkets: () =>
    withFallback(
      () => request<MarketInfo[]>({ url: '/markets' }),
      async () => (await loadMock()).MARKETS,
    ),

  searchSymbols: (keyword: string, market?: MarketKey, limit = 20) =>
    withFallback(
      () =>
        request<SymbolInfo[]>({
          url: '/markets/search',
          params: { keyword, market, limit },
        }),
      async () => (await loadMock()).searchCatalog(keyword, market, limit),
    ),

  symbols: (market: MarketKey, keyword = '', limit = 50) =>
    withFallback(
      () => request<SymbolInfo[]>({ url: `/markets/${market}/symbols`, params: { keyword, limit } }),
      async () => {
        const mock = await loadMock()
        return keyword ? mock.searchCatalog(keyword, market, limit) : mock.catalog(market).slice(0, limit)
      },
    ),

  futuresCatalog: () =>
    withFallback(
      () => request<FuturesCatalog>({ url: '/markets/futures/catalog' }),
      () => ({
        generated_at: '',
        total_products: 0,
        total_contracts: 0,
        exchanges: [],
      }),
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
      async () => (await loadMock()).mockKline(params.market, params.symbol, params.period ?? '1d', params.limit ?? 500),
    ),

  quote: (market: MarketKey, symbol: string) =>
    withFallback(
      () => request<QuoteSnapshot>({ url: `/markets/${market}/quote`, params: { symbol } }),
      async () => (await loadMock()).mockQuote(market, symbol),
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
      async () => {
        const mock = await loadMock()
        return symbols.map((symbol) => mock.mockQuote(market, symbol))
      },
    ),

  orderbook: (market: MarketKey, symbol: string, depth = 5) =>
    withFallback(
      () => request<OrderBookResponse>({ url: `/markets/${market}/orderbook`, params: { symbol, depth } }),
      async () => (await loadMock()).mockOrderbook(market, symbol, depth),
    ),

  snapshot: (market: MarketKey, limit = 5) =>
    withFallback(
      () =>
        request<{ market: string; count: number; quotes: QuoteSnapshot[] }>({
          url: `/markets/${market}/snapshot`,
          params: { limit },
        }),
      async () => {
        const mock = await loadMock()
        return {
          market,
          count: limit,
          quotes: mock
            .catalog(market)
            .slice(0, limit)
            .map((item) => mock.mockQuote(market, item.symbol)),
        }
      },
    ),

  sentiment: (market: MarketKey, limit = 10) =>
    withFallback(
      () =>
        request<MarketSentiment>({
          url: `/markets/${market}/sentiment`,
          params: { limit },
          timeout: 120_000,
        }),
      async () => {
        const mock = await loadMock()
        const items: MarketSentimentItem[] = mock.catalog(market).map((item) => {
          const quote = mock.mockQuote(market, item.symbol)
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
          name: mock.MARKETS.find((entry) => entry.key === market)?.name ?? market,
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

  bondYields: () =>
    withFallback(
      () =>
        request<BondYieldOverview>({
          url: '/markets/bonds/yields',
          timeout: 60_000,
        }),
      () => offlineBondYields(),
    ),

  bondYieldHistory: (region: 'cn' | 'us', tenor: number, limit = 1000) =>
    withFallback(
      () =>
        request<BondYieldHistory>({
          url: `/markets/bonds/yields/${region}/${tenor}/history`,
          params: { limit },
          timeout: 60_000,
        }),
      () => ({
        region,
        region_name: region === 'cn' ? '中国' : '美国',
        name: `${region === 'cn' ? '中国' : '美国'}${tenor}年期国债`,
        tenor_years: tenor,
        period: '1d' as const,
        source: '离线模式',
        as_of: '',
        bars: [],
      }),
    ),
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
      async () => (keyword ? (await loadMock()).searchCatalog(keyword, market, limit) : []),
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
      () =>
        request<{ removed: number; stats: StoreOverview['stats'] }>({
          url: '/data/store',
          method: 'DELETE',
          params,
        }),
      () => ({ removed: 0, stats: EMPTY_STORE.stats }),
    ),
}
