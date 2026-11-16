/**
 * 离线演示数据源。
 *
 * 当后端不可达时，前端自动切换到本模块，保证行情中心、策略面板、回测中心
 * 都能完整交互。行情生成算法与后端 `SimulatedAdapter` 一致（确定性 GBM +
 * 有限的周期项），因此同一品种在同一周期下的形态与后端一致。
 */
import type {
  BacktestMetrics,
  BacktestRequest,
  BacktestResult,
  EquityPoint,
  KlineBar,
  KlineResponse,
  MarketInfo,
  MarketKey,
  OrderBookResponse,
  Period,
  QuoteSnapshot,
  StrategyDetail,
  StrategyRead,
  StrategyTemplate,
  StrategyVersionRead,
  SymbolInfo,
  TradeRecord,
} from '@/types'

export const MARKETS: MarketInfo[] = [
  {
    key: 'a_share',
    name: 'A 股',
    currency: 'CNY',
    timezone: 'Asia/Shanghai',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['000001', '300750', '601318', '000858', '600036'],
    source: '离线演示',
    description: '沪深京三市股票，支持日线与分钟线，前/后复权。',
    supports_orderbook: true,
    trading_hours: '09:30-11:30, 13:00-15:00',
  },
  {
    key: 'futures',
    name: '期货',
    currency: 'CNY',
    timezone: 'Asia/Shanghai',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['RB0', 'IF0', 'AU0', 'CU0', 'M0', 'SC0'],
    source: '离线演示',
    description: '国内商品与金融期货主连合约，含持仓量字段。',
    supports_orderbook: true,
    trading_hours: '09:00-15:00, 21:00-次日 02:30',
  },
  {
    key: 'metals',
    name: '贵金属',
    currency: 'CNY',
    timezone: 'Asia/Shanghai',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['Au99.99', 'Au(T+D)', 'Ag(T+D)', 'XAUUSD', 'XAGUSD'],
    source: '离线演示',
    description: '上金所现货延期与伦敦金/银报价。',
    supports_orderbook: true,
    trading_hours: '09:00-15:30, 20:00-次日 02:30',
  },
  {
    key: 'forex',
    name: '外汇',
    currency: 'MULTI',
    timezone: 'Asia/Shanghai',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['EURUSD', 'USDCNH', 'GBPUSD', 'USDJPY', 'AUDUSD'],
    source: '离线演示',
    description: '主要货币对即期报价，支持 7x24 合成分钟线。',
    supports_orderbook: true,
    trading_hours: '7x24',
  },
  {
    key: 'us_stock',
    name: '美股',
    currency: 'USD',
    timezone: 'America/New_York',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['AAPL', 'NVDA', 'MSFT', 'TSLA', 'SPY'],
    source: '离线演示',
    description: '纳斯达克 / 纽交所股票与 ETF。',
    supports_orderbook: true,
    trading_hours: '21:30-次日 04:00 (北京时间)',
  },
  {
    key: 'hk_stock',
    name: '港股',
    currency: 'HKD',
    timezone: 'Asia/Hong_Kong',
    periods: ['1m', '5m', '15m', '30m', '60m', '1d', '1w'],
    default_symbols: ['00700', '09988', '03690', '00941', '01810'],
    source: '离线演示',
    description: '港交所主板股票，支持港股通标的。',
    supports_orderbook: true,
    trading_hours: '09:30-12:00, 13:00-16:00',
  },
]

const CATALOG: Record<MarketKey, Array<[string, string, string, string]>> = {
  a_share: [
    ['000001', '平安银行', 'SZSE', '银行'],
    ['300750', '宁德时代', 'SZSE', '电池'],
    ['601318', '中国平安', 'SSE', '保险'],
    ['000858', '五粮液', 'SZSE', '白酒'],
    ['600036', '招商银行', 'SSE', '银行'],
    ['002594', '比亚迪', 'SZSE', '汽车'],
    ['601899', '紫金矿业', 'SSE', '有色金属'],
    ['688981', '中芯国际', 'SSE', '半导体'],
    ['600519', '贵州茅台', 'SSE', '白酒'],
  ],
  futures: [
    ['RB0', '螺纹钢主连', 'SHFE', '黑色'],
    ['IF0', '沪深300主连', 'CFFEX', '金融'],
    ['IC0', '中证500主连', 'CFFEX', '金融'],
    ['AU0', '沪金主连', 'SHFE', '贵金属'],
    ['AG0', '沪银主连', 'SHFE', '贵金属'],
    ['CU0', '沪铜主连', 'SHFE', '有色'],
    ['M0', '豆粕主连', 'DCE', '农产品'],
    ['SC0', '原油主连', 'INE', '能源'],
  ],
  metals: [
    ['Au99.99', '黄金现货', 'SGE', '贵金属'],
    ['Au(T+D)', '黄金延期', 'SGE', '贵金属'],
    ['Ag(T+D)', '白银延期', 'SGE', '贵金属'],
    ['XAUUSD', '伦敦金', 'OTC', '贵金属'],
    ['XAGUSD', '伦敦银', 'OTC', '贵金属'],
  ],
  forex: [
    ['EURUSD', '欧元美元', 'OTC', '欧系'],
    ['USDCNH', '美元离岸人民币', 'OTC', '人民币'],
    ['USDCNY', '美元人民币', 'CFETS', '人民币'],
    ['GBPUSD', '英镑美元', 'OTC', '欧系'],
    ['USDJPY', '美元日元', 'OTC', '日系'],
    ['AUDUSD', '澳元美元', 'OTC', '商品货币'],
  ],
  us_stock: [
    ['AAPL', '苹果', 'NASDAQ', '科技'],
    ['NVDA', '英伟达', 'NASDAQ', '半导体'],
    ['MSFT', '微软', 'NASDAQ', '科技'],
    ['TSLA', '特斯拉', 'NASDAQ', '汽车'],
    ['SPY', '标普500 ETF', 'NYSE', 'ETF'],
    ['QQQ', '纳指100 ETF', 'NASDAQ', 'ETF'],
  ],
  hk_stock: [
    ['00700', '腾讯控股', 'HKEX', '科技'],
    ['09988', '阿里巴巴-W', 'HKEX', '科技'],
    ['03690', '美团-W', 'HKEX', '消费'],
    ['00941', '中国移动', 'HKEX', '电信'],
    ['01810', '小米集团-W', 'HKEX', '科技'],
  ],
}

export function catalog(market: MarketKey): SymbolInfo[] {
  return (CATALOG[market] ?? []).map(([symbol, name, exchange, industry]) => ({
    symbol,
    name,
    market,
    exchange,
    currency: MARKETS.find((item) => item.key === market)?.currency ?? 'CNY',
    industry,
    extra: {},
  }))
}

export function searchCatalog(keyword: string, market?: MarketKey, limit = 20): SymbolInfo[] {
  const text = keyword.trim().toUpperCase()
  const markets: MarketKey[] = market ? [market] : MARKETS.map((item) => item.key)
  const scored: Array<{ score: number; item: SymbolInfo }> = []
  for (const key of markets) {
    for (const item of catalog(key)) {
      const symbol = item.symbol.toUpperCase()
      const name = item.name.toUpperCase()
      if (!text) scored.push({ score: 50, item })
      else if (symbol === text) scored.push({ score: 0, item })
      else if (symbol.startsWith(text)) scored.push({ score: 10, item })
      else if (symbol.includes(text)) scored.push({ score: 20, item })
      else if (name.includes(text)) scored.push({ score: 30, item })
      else if (item.industry.toUpperCase().includes(text)) scored.push({ score: 60, item })
    }
  }
  return scored
    .sort((a, b) => a.score - b.score || a.item.symbol.localeCompare(b.item.symbol))
    .slice(0, limit)
    .map((entry) => entry.item)
}

// ---------------------------------------------------------------- 行情生成
const PROFILE: Record<MarketKey, { base: number; vol: number; drift: number; tick: number; decimals: number }> = {
  a_share: { base: 38, vol: 0.32, drift: 0.06, tick: 0.01, decimals: 2 },
  futures: { base: 3800, vol: 0.22, drift: 0.03, tick: 1, decimals: 2 },
  metals: { base: 620, vol: 0.16, drift: 0.05, tick: 0.01, decimals: 2 },
  forex: { base: 1.085, vol: 0.08, drift: 0.005, tick: 0.0001, decimals: 5 },
  us_stock: { base: 185, vol: 0.38, drift: 0.12, tick: 0.01, decimals: 2 },
  hk_stock: { base: 108, vol: 0.34, drift: 0.04, tick: 0.01, decimals: 2 },
}

const PERIOD_MINUTES: Record<Period, number> = {
  '1m': 1,
  '5m': 5,
  '15m': 15,
  '30m': 30,
  '60m': 60,
  '1d': 1440,
  '1w': 10080,
  '1M': 43200,
}

function hashSeed(...parts: Array<string | number>): number {
  const text = parts.join('|')
  let hash = 2166136261
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return hash >>> 0
}

function mulberry32(seed: number) {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) >>> 0
    let t = state
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function gaussian(random: () => number): number {
  const u = Math.max(random(), 1e-9)
  const v = random()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v)
}

function basePrice(market: MarketKey, symbol: string): number {
  const known = BASE_PRICE[symbol.toUpperCase()]
  if (known) return known
  const profile = PROFILE[market]
  const jitter = (hashSeed(market, symbol.toUpperCase()) % 1000) / 1000
  return Number((profile.base * (0.55 + jitter * 1.1)).toFixed(profile.decimals))
}

/** 与后端 catalog 的 base_price 对齐，保证离线演示的价格量级不脱离现实。 */
const BASE_PRICE: Record<string, number> = {
  '600519': 1257, '000001': 11.5, '300750': 180, '601318': 45, '000858': 110,
  '600036': 38, '002594': 250, '601899': 18, '688981': 45,
  RB0: 3096, IF0: 4200, IC0: 6000, AU0: 560, AG0: 7200, CU0: 72000, M0: 3000, SC0: 520,
  'AU99.99': 947, 'AU(T+D)': 947, 'AG(T+D)': 11200, XAUUSD: 4381, XAGUSD: 66.9, 'PT99.95': 380,
  EURUSD: 1.17, USDCNH: 6.6868, USDCNY: 6.69, GBPUSD: 1.34, USDJPY: 150.2, AUDUSD: 0.66, USDCHF: 0.8,
  AAPL: 337, NVDA: 180, MSFT: 520, TSLA: 420, SPY: 650, QQQ: 580, GOOGL: 250, AMZN: 230,
  '00700': 426, '09988': 120, '03690': 100, '00941': 80, '01810': 25, '00939': 7, '02318': 55,
}

/**
 * 与服务端 SimulatedAdapter.price_path 保持一致：几何布朗运动 + 有限周期项。
 * 周期项叠加在累计对数价格之外，只塑造形态，不产生长期漂移。
 */
export function pricePath(market: MarketKey, symbol: string, period: Period, count: number): number[] {
  const profile = PROFILE[market]
  const random = mulberry32(hashSeed(market, symbol.toUpperCase(), period))
  const stepsPerYear = (365 * 24 * 60) / PERIOD_MINUTES[period]
  const dt = 1 / stepsPerYear
  const mu = (profile.drift - 0.5 * profile.vol ** 2) * dt
  const sigma = profile.vol * Math.sqrt(dt)
  const cycles = 2 + (hashSeed('cycles', market, symbol.toUpperCase(), period) % 3)
  const amplitude = sigma * Math.sqrt(count) * 0.6
  let logPrice = Math.log(basePrice(market, symbol))
  const prices: number[] = []
  for (let i = 0; i < count; i += 1) {
    logPrice += mu + sigma * gaussian(random)
    const phase = (i / Math.max(1, count - 1)) * 2 * Math.PI * cycles
    prices.push(Number(Math.exp(logPrice + Math.sin(phase) * amplitude).toFixed(profile.decimals)))
  }
  return prices
}

function timestamps(period: Period, count: number): string[] {
  const minutes = PERIOD_MINUTES[period]
  const end = new Date()
  end.setSeconds(0, 0)
  const out: string[] = []
  if (period === '1d' || period === '1w' || period === '1M') {
    const stepDays = period === '1d' ? 1 : period === '1w' ? 7 : 30
    const cursor = new Date(end)
    cursor.setHours(15, 0, 0, 0)
    while (out.length < count) {
      out.push(formatTime(cursor, period))
      cursor.setDate(cursor.getDate() - stepDays)
      while (cursor.getDay() === 0 || cursor.getDay() === 6) {
        cursor.setDate(cursor.getDate() - 1)
      }
    }
    return out.reverse()
  }
  for (let i = count - 1; i >= 0; i -= 1) {
    out.push(formatTime(new Date(end.getTime() - i * minutes * 60_000), period))
  }
  return out
}

function formatTime(date: Date, period: Period): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  if (period === '1d' || period === '1w' || period === '1M') return `${day}T15:00`
  return `${day}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function mockKline(
  market: MarketKey,
  symbol: string,
  period: Period = '1d',
  limit = 500,
): KlineResponse {
  const profile = PROFILE[market]
  const times = timestamps(period, limit)
  const closes = pricePath(market, symbol, period, limit)
  const random = mulberry32(hashSeed('ohlc', market, symbol.toUpperCase(), period))
  const bars: KlineBar[] = []
  const previousClose = closes[0] * (1 - (random() - 0.5) * 0.01)
  for (let i = 0; i < limit; i += 1) {
    const close = closes[i]
    const open = i === 0 ? Number(previousClose.toFixed(profile.decimals)) : closes[i - 1]
    const spread = Math.abs(gaussian(random)) * 0.004 * close
    const high = Number((Math.max(open, close) + spread).toFixed(profile.decimals))
    const low = Number((Math.min(open, close) - spread).toFixed(profile.decimals))
    const volumeScale = ['a_share', 'us_stock', 'hk_stock'].includes(market) ? 1_000_000 : 50_000
    const volume = Math.abs(gaussian(random) * 0.35 + 1) * volumeScale
    bars.push({
      time: times[i],
      open,
      high,
      low,
      close,
      volume: Number(volume.toFixed(2)),
      amount: Number((volume * close).toFixed(2)),
      open_interest: market === 'futures' ? Number((volume * 0.35).toFixed(2)) : 0,
    })
  }
  const known = catalog(market).find((item) => item.symbol.toUpperCase() === symbol.toUpperCase())
  return {
    market,
    symbol,
    name: known?.name ?? symbol,
    period,
    adjust: 'none',
    source: '离线演示',
    bars,
  }
}

export function mockQuote(market: MarketKey, symbol: string): QuoteSnapshot {
  const response = mockKline(market, symbol, '1d', 3)
  const bars = response.bars
  const last = bars[bars.length - 1]
  const prev = bars.length > 1 ? bars[bars.length - 2] : last
  const change = last.close - prev.close
  const profile = PROFILE[market]
  return {
    market,
    symbol,
    name: response.name,
    price: last.close,
    prev_close: prev.close,
    open: last.open,
    high: last.high,
    low: last.low,
    change: Number(change.toFixed(profile.decimals)),
    change_pct: prev.close ? Number(((change / prev.close) * 100).toFixed(4)) : 0,
    volume: last.volume,
    amount: last.amount,
    bid: Number((last.close - profile.tick).toFixed(profile.decimals)),
    ask: Number((last.close + profile.tick).toFixed(profile.decimals)),
    amplitude: prev.close ? Number((((last.high - last.low) / prev.close) * 100).toFixed(4)) : 0,
    turnover_rate: (hashSeed('turnover', symbol) % 500) / 100,
    currency: MARKETS.find((item) => item.key === market)?.currency ?? 'CNY',
    status: 'trading',
    timestamp: new Date().toISOString(),
    source: '离线演示',
    extra: { note: '后端不可达时的本地演示数据' },
  }
}

export function mockOrderbook(market: MarketKey, symbol: string, depth = 5): OrderBookResponse {
  const quote = mockQuote(market, symbol)
  const profile = PROFILE[market]
  const random = mulberry32(hashSeed('book', market, symbol.toUpperCase(), Math.floor(Date.now() / 3000)))
  const bids = Array.from({ length: depth }, (_, index) => ({
    level: index + 1,
    price: Number((quote.price - profile.tick * (index + 1)).toFixed(profile.decimals)),
    volume: Math.round(Math.abs(gaussian(random) * 0.4 + 1) * 1200),
  }))
  const asks = Array.from({ length: depth }, (_, index) => ({
    level: index + 1,
    price: Number((quote.price + profile.tick * (index + 1)).toFixed(profile.decimals)),
    volume: Math.round(Math.abs(gaussian(random) * 0.4 + 1) * 1200),
  }))
  return {
    market,
    symbol,
    bids,
    asks,
    bids_volume: bids.reduce((sum, item) => sum + item.volume, 0),
    asks_volume: asks.reduce((sum, item) => sum + item.volume, 0),
    spread: Number((asks[0].price - bids[0].price).toFixed(profile.decimals)),
    timestamp: new Date().toISOString(),
    source: '离线演示',
  }
}

// ---------------------------------------------------------------- 策略
const CODE_DUAL_MA = `"""双均线趋势策略：快线上穿慢线做多，下穿平仓。"""

import pandas as pd
import talib
from akquant import BoolParam, IntParam, Strategy

PARAMS = [
    {
        "name": "fast",
        "label": "快线周期",
        "type": "int",
        "default": 5,
        "min": 2,
        "max": 120,
        "step": 1,
        "description": "短期均线窗口",
    },
    {
        "name": "slow",
        "label": "慢线周期",
        "type": "int",
        "default": 20,
        "min": 5,
        "max": 250,
        "step": 1,
        "description": "长期均线窗口",
    },
    {
        "name": "allow_short",
        "label": "允许做空",
        "type": "bool",
        "default": False,
        "description": "下穿时反手做空（期货/外汇适用）",
    },
]


def generate_signals(df, params):
    fast = int(params.get("fast", 5))
    slow = int(params.get("slow", 20))
    allow_short = bool(params.get("allow_short", False))
    if fast >= slow:
        raise ValueError("快线周期必须小于慢线周期")

    close = pd.Series(df["close"], dtype="float64")
    ma_fast = pd.Series(talib.SMA(close.to_numpy(), timeperiod=fast), index=df.index)
    ma_slow = pd.Series(talib.SMA(close.to_numpy(), timeperiod=slow), index=df.index)

    signal = (ma_fast > ma_slow).astype(int)
    if allow_short:
        signal = signal - (ma_fast < ma_slow).astype(int)
    return signal.fillna(0).astype(int)


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    fast = IntParam(5, title="快线周期", description="短期均线窗口", ge=2, le=120)
    slow = IntParam(20, title="慢线周期", description="长期均线窗口", ge=5, le=250)
    allow_short = BoolParam(False, title="允许做空", description="下穿时反手做空（期货/外汇适用）")

    history_window = 320
    warmup_period = 1
    target_weight = 0.95

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        return frame

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(
                symbol=bar.symbol,
                target_percent=self.target_weight * target,
            )
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
`

const CODE_RSI = `"""RSI 超卖反转策略：RSI 低于下阈值买入，高于上阈值卖出。"""

import pandas as pd
import talib
from akquant import FloatParam, IntParam, Strategy

PARAMS = [
    {"name": "window", "label": "RSI 窗口", "type": "int", "default": 14, "min": 2, "max": 60, "step": 1},
    {"name": "entry", "label": "买入阈值", "type": "float", "default": 30.0, "min": 5, "max": 50, "step": 1},
    {"name": "exit", "label": "卖出阈值", "type": "float", "default": 70.0, "min": 50, "max": 95, "step": 1},
]


def _rsi(close, window):
    values = pd.Series(close, dtype="float64")
    return pd.Series(
        talib.RSI(values.to_numpy(), timeperiod=window),
        index=getattr(close, "index", None),
    )


def generate_signals(df, params):
    window = int(params.get("window", 14))
    entry = float(params.get("entry", 30))
    exit_ = float(params.get("exit", 70))
    rsi = _rsi(df["close"], window)

    signal = []
    position = 0
    for value in rsi:
        if value != value:  # NaN
            signal.append(0)
            continue
        if position == 0 and value < entry:
            position = 1
        elif position == 1 and value > exit_:
            position = 0
        signal.append(position)
    return signal


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    window = IntParam(14, title="RSI 窗口", ge=2, le=60)
    entry = FloatParam(30.0, title="买入阈值", ge=5, le=50)
    exit = FloatParam(70.0, title="卖出阈值", ge=50, le=95)

    history_window = 320
    warmup_period = 1
    target_weight = 0.95

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        return frame

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(
                symbol=bar.symbol,
                target_percent=self.target_weight * target,
            )
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
`

const CODE_BREAKOUT = `"""唐奇安通道突破策略：突破前 N 根最高价入场，跌破前 M 根最低价或触发 ATR 止损离场。"""

import pandas as pd
import talib
from akquant import FloatParam, IntParam, Strategy

PARAMS = [
    {
        "name": "entry_window",
        "label": "入场窗口",
        "type": "int",
        "default": 20,
        "min": 3,
        "max": 250,
        "step": 1,
    },
    {
        "name": "exit_window",
        "label": "离场窗口",
        "type": "int",
        "default": 10,
        "min": 2,
        "max": 250,
        "step": 1,
    },
    {
        "name": "atr_stop",
        "label": "ATR 止损倍数",
        "type": "float",
        "default": 2.0,
        "min": 0,
        "max": 10,
        "step": 0.5,
    },
]


def _atr(df, window=14):
    high = pd.Series(df["high"], dtype="float64")
    low = pd.Series(df["low"], dtype="float64")
    close = pd.Series(df["close"], dtype="float64")
    return pd.Series(
        talib.ATR(high.to_numpy(), low.to_numpy(), close.to_numpy(), timeperiod=window),
        index=df.index,
    )


def generate_signals(df, params):
    entry_window = int(params.get("entry_window", 20))
    exit_window = int(params.get("exit_window", 10))
    atr_stop = float(params.get("atr_stop", 2.0))

    # 关键点：通道必须用「前 N 根」的高/低点，否则当根 close 永远无法突破含自身的最高价
    high = pd.Series(df["high"], dtype="float64")
    low = pd.Series(df["low"], dtype="float64")
    upper = pd.Series(
        talib.MAX(high.to_numpy(), timeperiod=entry_window),
        index=df.index,
    ).shift(1)
    lower = pd.Series(
        talib.MIN(low.to_numpy(), timeperiod=exit_window),
        index=df.index,
    ).shift(1)
    atr = _atr(df)

    signal = []
    position = 0
    stop_price = 0.0
    for i in range(len(df)):
        close = df["close"].iloc[i]
        if position == 0:
            if upper.iloc[i] == upper.iloc[i] and close > upper.iloc[i]:
                position = 1
                stop_price = close - atr_stop * atr.iloc[i]
        else:
            if close < stop_price or (lower.iloc[i] == lower.iloc[i] and close < lower.iloc[i]):
                position = 0
        signal.append(position)
    return signal


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    entry_window = IntParam(20, title="入场窗口", ge=3, le=250)
    exit_window = IntParam(10, title="离场窗口", ge=2, le=250)
    atr_stop = FloatParam(2.0, title="ATR 止损倍数", ge=0, le=10)

    history_window = 320
    warmup_period = 1
    target_weight = 0.95

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        return frame

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(
                symbol=bar.symbol,
                target_percent=self.target_weight * target,
            )
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
`

const CODE_MOMENTUM = `"""动量轮动策略：N 日收益率超过阈值做多，跌破 0 离场。"""

import pandas as pd
import talib
from akquant import FloatParam, IntParam, Strategy

PARAMS = [
    {"name": "lookback", "label": "动量窗口", "type": "int", "default": 20, "min": 2, "max": 250, "step": 1},
    {
        "name": "threshold",
        "label": "开仓阈值(%)",
        "type": "float",
        "default": 2.0,
        "min": 0,
        "max": 50,
        "step": 0.5,
    },
    {"name": "smooth", "label": "信号平滑", "type": "int", "default": 3, "min": 1, "max": 30, "step": 1},
]


def generate_signals(df, params):
    lookback = int(params.get("lookback", 20))
    threshold = float(params.get("threshold", 2.0)) / 100.0
    smooth = int(params.get("smooth", 3))

    close = pd.Series(df["close"], dtype="float64")
    raw_momentum = talib.ROCP(close.to_numpy(), timeperiod=lookback)
    momentum = pd.Series(
        talib.SMA(raw_momentum, timeperiod=smooth),
        index=df.index,
    )
    signal = (momentum > threshold).astype(int)
    return signal.fillna(0).astype(int)


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    lookback = IntParam(20, title="动量窗口", ge=2, le=250)
    threshold = FloatParam(2.0, title="开仓阈值(%)", ge=0, le=50)
    smooth = IntParam(3, title="信号平滑", ge=1, le=30)

    history_window = 320
    warmup_period = 1
    target_weight = 0.95

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        return frame

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(
                symbol=bar.symbol,
                target_percent=self.target_weight * target,
            )
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
`

export const TEMPLATES: StrategyTemplate[] = [
  {
    key: 'dual_ma',
    name: '双均线趋势',
    description: '经典双均线交叉趋势跟随，适合股票与期货日线。',
    market: 'a_share',
    symbol: '000001',
    period: '1d',
    tags: ['趋势', '均线', '入门'],
    code: CODE_DUAL_MA,
  },
  {
    key: 'rsi_reversion',
    name: 'RSI 超卖反转',
    description: '震荡市场均值回归策略，适合外汇与贵金属。',
    market: 'forex',
    symbol: 'EURUSD',
    period: '60m',
    tags: ['均值回归', 'RSI'],
    code: CODE_RSI,
  },
  {
    key: 'breakout',
    name: '唐奇安通道突破',
    description: '海龟式通道突破，适合期货与贵金属趋势行情。',
    market: 'futures',
    symbol: 'RB0',
    period: '1d',
    tags: ['突破', '趋势'],
    code: CODE_BREAKOUT,
  },
  {
    key: 'momentum',
    name: '动量轮动',
    description: '基于 N 日动量的择时策略。',
    market: 'us_stock',
    symbol: 'AAPL',
    period: '1d',
    tags: ['动量', '择时'],
    code: CODE_MOMENTUM,
  },
]

const STORAGE_KEY = 'quant-platform-strategies'

interface MockStore {
  nextId: number
  items: StrategyDetail[]
}

function loadStore(): MockStore {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw) as MockStore
  } catch {
    /* ignore */
  }
  const seeded: MockStore = { nextId: 1, items: [] }
  for (const template of TEMPLATES.slice(0, 3)) {
    seeded.items.push(makeStrategy(seeded, template))
  }
  saveStore(seeded)
  return seeded
}

function saveStore(store: MockStore): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(store))
  } catch {
    /* ignore */
  }
}

function parseParamSpecs(code: string): StrategyDetail['param_specs'] {
  const specs: StrategyDetail['param_specs'] = []
  const block = code.match(/PARAMS\s*=\s*\[([\s\S]*?)\n\]/)
  if (block) {
    const entries = block[1].match(/\{[^}]*\}/g) ?? []
    for (const entry of entries) {
      try {
        const parsed = JSON.parse(entry.replace(/'/g, '"')) as Record<string, unknown>
        specs.push({
          name: String(parsed.name),
          label: String(parsed.label ?? parsed.name),
          type: (parsed.type as 'int') ?? 'float',
          default: parsed.default ?? null,
          min: (parsed.min as number) ?? null,
          max: (parsed.max as number) ?? null,
          step: (parsed.step as number) ?? null,
          choices: (parsed.choices as unknown[]) ?? [],
          description: String(parsed.description ?? ''),
        })
      } catch {
        /* 单个参数解析失败忽略 */
      }
    }
    return specs
  }

  const inline = /^\s*(\w+)\s*=\s*(IntParam|FloatParam|BoolParam|ChoiceParam)\(([^)]*)\)/gm
  for (const match of code.matchAll(inline)) {
    const [, name, constructor, args] = match
    const defaultText = args.split(',', 1)[0]?.trim() ?? ''
    let defaultValue: unknown = defaultText
    try {
      defaultValue = JSON.parse(defaultText.replace(/'/g, '"'))
    } catch {
      /* keep raw literal */
    }
    const title = args.match(/\btitle\s*=\s*(['"])(.*?)\1/)?.[2] ?? name
    const description = args.match(/\bdescription\s*=\s*(['"])(.*?)\1/)?.[2] ?? ''
    const minText = args.match(/\bge\s*=\s*(-?\d+(?:\.\d+)?)/)?.[1]
    const maxText = args.match(/\ble\s*=\s*(-?\d+(?:\.\d+)?)/)?.[1]
    const choicesText = args.match(/\bchoices\s*=\s*\(([^)]*)\)/)?.[1] ?? ''
    const choices = choicesText
      .split(',')
      .map((item) => item.trim().replace(/^['"]|['"]$/g, ''))
      .filter(Boolean)
    specs.push({
      name,
      label: title,
      type:
        constructor === 'IntParam'
          ? 'int'
          : constructor === 'BoolParam'
            ? 'bool'
            : constructor === 'ChoiceParam'
              ? 'enum'
              : 'float',
      default: defaultValue,
      min: minText ? Number(minText) : null,
      max: maxText ? Number(maxText) : null,
      step: constructor === 'IntParam' ? 1 : constructor === 'FloatParam' ? 0.05 : null,
      choices,
      description,
    })
  }
  return specs
}

function defaultParams(specs: StrategyDetail['param_specs']): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  specs.forEach((spec) => {
    if (spec.default !== null && spec.default !== undefined) out[spec.name] = spec.default
  })
  return out
}

function makeStrategy(store: MockStore, template: StrategyTemplate): StrategyDetail {
  const specs = parseParamSpecs(template.code)
  const params = defaultParams(specs)
  const now = new Date().toISOString()
  const version: StrategyVersionRead = {
    id: store.nextId * 100 + 1,
    version_no: 1,
    code: template.code,
    params,
    note: '初始版本',
    created_at: now,
  }
  const id = store.nextId
  store.nextId += 1
  return {
    id,
    name: `${template.name}-${Math.floor(Math.random() * 900 + 100)}`,
    description: template.description,
    market: template.market,
    symbol: template.symbol,
    period: template.period,
    status: 'draft',
    tags: [...template.tags],
    params,
    latest_version: 1,
    archived: false,
    created_at: now,
    updated_at: now,
    code: template.code,
    param_specs: specs,
    versions: [version],
    run_count: 0,
    last_run_at: null,
  }
}

export const mockStrategyApi = {
  templates: () => TEMPLATES,
  list(params: { keyword?: string; market?: MarketKey; status?: string; include_archived?: boolean } = {}) {
    const store = loadStore()
    const items = store.items.filter((item) => {
      if (!params.include_archived && item.archived) return false
      if (params.market && item.market !== params.market) return false
      if (params.status && item.status !== params.status) return false
      if (params.keyword && !`${item.name}${item.description}`.includes(params.keyword)) return false
      return true
    })
    return { total: items.length, page: 1, page_size: 20, items: items as StrategyRead[] }
  },
  detail(id: number): StrategyDetail {
    const store = loadStore()
    const found = store.items.find((item) => item.id === id)
    if (!found) throw new Error('策略不存在')
    return found
  },
  create(payload: { name: string; template?: string | null; code?: string | null; symbol?: string; tags?: string[] }) {
    const store = loadStore()
    const template = TEMPLATES.find((item) => item.key === payload.template) ?? TEMPLATES[0]
    const strategy = makeStrategy(store, template)
    strategy.name = payload.name
    if (payload.code) strategy.code = payload.code
    if (payload.symbol) strategy.symbol = payload.symbol
    if (payload.tags?.length) strategy.tags = payload.tags
    strategy.param_specs = parseParamSpecs(strategy.code)
    strategy.params = defaultParams(strategy.param_specs)
    strategy.versions[0].code = strategy.code
    strategy.versions[0].params = strategy.params
    store.items.unshift(strategy)
    saveStore(store)
    return strategy
  },
  update(id: number, payload: Partial<StrategyDetail>) {
    const store = loadStore()
    const found = store.items.find((item) => item.id === id)
    if (!found) throw new Error('策略不存在')
    Object.assign(found, payload, { updated_at: new Date().toISOString() })
    saveStore(store)
    return found
  },
  remove(id: number) {
    const store = loadStore()
    store.items = store.items.filter((item) => item.id !== id)
    saveStore(store)
  },
  saveVersion(id: number, payload: { code: string; params?: Record<string, unknown>; note?: string }) {
    const store = loadStore()
    const found = store.items.find((item) => item.id === id)
    if (!found) throw new Error('策略不存在')
    found.latest_version += 1
    found.code = payload.code
    found.param_specs = parseParamSpecs(payload.code)
    found.params = payload.params ?? defaultParams(found.param_specs)
    found.versions.unshift({
      id: id * 100 + found.latest_version,
      version_no: found.latest_version,
      code: payload.code,
      params: found.params,
      note: payload.note ?? '',
      created_at: new Date().toISOString(),
    })
    found.updated_at = new Date().toISOString()
    saveStore(store)
    return found
  },
  rollback(id: number, versionNo: number) {
    const store = loadStore()
    const found = store.items.find((item) => item.id === id)
    const version = found?.versions.find((item) => item.version_no === versionNo)
    if (!found || !version) throw new Error('版本不存在')
    return mockStrategyApi.saveVersion(id, {
      code: version.code,
      params: version.params,
      note: `回滚自 v${versionNo}`,
    })
  },
  action(id: number, action: 'start' | 'stop' | 'archive' | 'restore') {
    const map = { start: 'running', stop: 'stopped', archive: 'archived', restore: 'draft' } as const
    return mockStrategyApi.update(id, {
      status: map[action] as StrategyDetail['status'],
      archived: action === 'archive',
    })
  },
  validate(code: string) {
    const isAkQuant =
      /class\s+\w+\s*\(\s*(?:aq\.)?Strategy\s*\)/.test(code) &&
      /evaluate_(?:signals|weights|portfolio_weights)/.test(code)
    if (!isAkQuant) {
      throw new Error('策略必须定义 AKQuant Strategy 类及 evaluate_signals 兼容入口')
    }
    return parseParamSpecs(code)
  },
  debug(
    id: number,
    payload: {
      code?: string
      market?: MarketKey
      symbol?: string
      period?: Period
      limit?: number
      params?: Record<string, unknown>
      persist?: boolean
    },
  ) {
    const strategy = mockStrategyApi.detail(id)
    const code = payload.code ?? strategy.code
    const market = payload.market ?? strategy.market
    const symbol = payload.symbol ?? strategy.symbol
    const period = payload.period ?? strategy.period
    const limit = payload.limit ?? 300
    const params = { ...strategy.params, ...payload.params }
    const started = performance.now()
    const kline = mockKline(market, symbol, period, limit)
    const signals = simulateSignals(kline.bars, params)
    const preview: Array<{ time: string; equity: number; benchmark: number; position: number }> = []
    const changePoints: Array<{ time: string; signal: number; price: number; reason: string }> = []
    let equity = 1
    let benchmark = 1
    let previous = 0
    kline.bars.forEach((bar, index) => {
      const ret = index === 0 ? 0 : bar.close / kline.bars[index - 1].close - 1
      const position = index === 0 ? 0 : signals[index - 1]
      equity *= 1 + position * ret
      benchmark *= 1 + ret
      if (signals[index] !== previous) {
        changePoints.push({
          time: bar.time,
          signal: signals[index],
          price: bar.close,
          reason: signals[index] > 0 ? '开多' : signals[index] < 0 ? '开空' : '平仓',
        })
        previous = signals[index]
      }
      if (index >= kline.bars.length - 120) {
        preview.push({
          time: bar.time,
          equity: Number(equity.toFixed(4)),
          benchmark: Number(benchmark.toFixed(4)),
          position,
        })
      }
    })
    if (payload.persist && payload.code) {
      mockStrategyApi.saveVersion(id, { code, params, note: '调试保存' })
    }
    return {
      ok: true,
      message: `离线模式执行成功（${limit} 根 K 线）`,
      errors: [] as string[],
      metrics: {
        bars: limit,
        signal_changes: changePoints.length,
        final_equity: Number(equity.toFixed(4)),
        total_return: Number((equity - 1).toFixed(4)),
      },
      signals: changePoints.slice(-200),
      tail_equity: preview,
      param_specs: parseParamSpecs(code),
      saved_version: payload.persist ? strategy.latest_version + 1 : null,
      elapsed_ms: Number((performance.now() - started).toFixed(2)),
    }
  },
}

/** 离线模式下用 JS 版本的双均线近似 generate_signals 的行为。 */
function simulateSignals(bars: KlineBar[], params: Record<string, unknown>): number[] {
  const fast = Number(params.fast ?? 5)
  const slow = Number(params.slow ?? 20)
  const closes = bars.map((bar) => bar.close)
  const ma = (window: number, index: number) => {
    if (index + 1 < window) return null
    const slice = closes.slice(index + 1 - window, index + 1)
    return slice.reduce((sum, value) => sum + value, 0) / window
  }
  return closes.map((_, index) => {
    const short = ma(fast, index)
    const long = ma(slow, index)
    if (short === null || long === null) return 0
    return short > long ? 1 : 0
  })
}

// ---------------------------------------------------------------- 回测
function maxDrawdown(equity: number[]): { worst: number; duration: number; series: number[] } {
  let peak = equity[0] ?? 1
  let worst = 0
  let duration = 0
  let longest = 0
  const series: number[] = []
  equity.forEach((value) => {
    peak = Math.max(peak, value)
    const drawdown = value / peak - 1
    worst = Math.min(worst, drawdown)
    series.push(drawdown)
    if (drawdown < -1e-9) {
      duration += 1
      longest = Math.max(longest, duration)
    } else {
      duration = 0
    }
  })
  return { worst, duration: longest, series }
}

export function mockBacktest(payload: BacktestRequest): BacktestResult {
  const market = payload.market ?? 'a_share'
  const symbol = payload.symbol ?? '000001'
  const period = payload.period ?? '1d'
  const bars = payload.bars ?? 500
  const initial = payload.initial_capital ?? 1_000_000
  const commissionRate = payload.commission_rate ?? 0.0003
  const slippage = (payload.slippage_bps ?? 1) / 10_000
  const stampDuty = payload.stamp_duty ?? 0
  const positionPct = payload.position_pct ?? 0.95
  const started = performance.now()

  const kline = mockKline(market, symbol, period, bars)
  const signals = simulateSignals(kline.bars, payload.params ?? {})
  const equityCurve: EquityPoint[] = []
  const trades: TradeRecord[] = []
  let equity = initial
  let benchmark = initial
  let position = 0
  let openIndex = -1
  let openPrice = 0
  let commissionTotal = 0
  let turnover = 0
  const returns: number[] = []

  kline.bars.forEach((bar, index) => {
    const prevClose = index > 0 ? kline.bars[index - 1].close : bar.close
    const target = index === 0 ? 0 : signals[index - 1]
    const ret = index === 0 ? 0 : bar.close / prevClose - 1
    const barReturn = position * ret

    if (target !== position) {
      const delta = Math.abs(target - position)
      turnover += delta
      const notional = equity * positionPct * delta
      const cost = notional * (commissionRate + slippage) + (target < position ? notional * stampDuty : 0)
      commissionTotal += cost
      equity -= cost
      if (position !== 0 && openIndex >= 0) {
        const size = (initial * positionPct) / openPrice
        const pnl = (bar.close - openPrice) * size * (position > 0 ? 1 : -1) - cost
        trades.push({
          open_time: kline.bars[openIndex].time,
          close_time: bar.time,
          direction: position > 0 ? 'long' : 'short',
          open_price: openPrice,
          close_price: bar.close,
          size: Number(size.toFixed(4)),
          pnl: Number(pnl.toFixed(2)),
          return_pct: Number((pnl / (initial * positionPct)).toFixed(6)),
          commission: Number(cost.toFixed(2)),
          holding_bars: index - openIndex,
          exit_reason: 'signal',
        })
      }
      if (target !== 0) {
        openIndex = index
        openPrice = bar.close
      }
      position = target
    }

    equity *= 1 + barReturn
    returns.push(barReturn)
    benchmark *= 1 + ret
    equityCurve.push({
      time: bar.time,
      equity: Number(equity.toFixed(2)),
      benchmark: Number((benchmark / initial).toFixed(6)),
      drawdown: 0,
      position,
    })
  })

  const { worst, duration, series } = maxDrawdown(equityCurve.map((point) => point.equity))
  equityCurve.forEach((point, index) => {
    point.drawdown = Number(series[index].toFixed(6))
  })

  const finalEquity = equityCurve[equityCurve.length - 1]?.equity ?? initial
  const totalReturn = finalEquity / initial - 1
  const years = bars / 252
  const annualReturn = (1 + totalReturn) ** (1 / Math.max(years, 1e-9)) - 1
  const mean = returns.reduce((sum, value) => sum + value, 0) / Math.max(returns.length, 1)
  const variance =
    returns.reduce((sum, value) => sum + (value - mean) ** 2, 0) / Math.max(returns.length - 1, 1)
  const std = Math.sqrt(variance)
  const annualVol = std * Math.sqrt(252)
  const sharpe = std > 0 ? ((mean - 0.02 / 252) / std) * Math.sqrt(252) : 0
  const downside = returns.filter((value) => value < 0)
  const downsideStd =
    downside.length > 1
      ? Math.sqrt(downside.reduce((sum, value) => sum + value ** 2, 0) / (downside.length - 1))
      : 0
  const sortino = downsideStd > 0 ? ((mean - 0.02 / 252) / downsideStd) * Math.sqrt(252) : 0
  const wins = trades.filter((trade) => trade.pnl > 0)
  const losses = trades.filter((trade) => trade.pnl < 0)

  const metrics: BacktestMetrics = {
    initial_capital: initial,
    final_equity: Number(finalEquity.toFixed(2)),
    total_return: Number(totalReturn.toFixed(6)),
    annual_return: Number(annualReturn.toFixed(6)),
    benchmark_return: Number((benchmark / initial - 1).toFixed(6)),
    excess_return: Number((totalReturn - (benchmark / initial - 1)).toFixed(6)),
    annual_volatility: Number(annualVol.toFixed(6)),
    sharpe_ratio: Number(sharpe.toFixed(4)),
    sortino_ratio: Number(sortino.toFixed(4)),
    calmar_ratio: Number((annualReturn / Math.max(Math.abs(worst), 1e-9)).toFixed(4)),
    max_drawdown: Number(worst.toFixed(6)),
    max_drawdown_duration: duration,
    win_rate: trades.length ? Number((wins.length / trades.length).toFixed(4)) : 0,
    profit_factor: losses.length
      ? Number(
          (
            wins.reduce((sum, trade) => sum + trade.pnl, 0) /
            Math.abs(losses.reduce((sum, trade) => sum + trade.pnl, 0))
          ).toFixed(4),
        )
      : wins.length
        ? 99
        : 0,
    trade_count: trades.length,
    avg_win: wins.length
      ? Number((wins.reduce((sum, trade) => sum + trade.pnl, 0) / wins.length).toFixed(2))
      : 0,
    avg_loss: losses.length
      ? Number((losses.reduce((sum, trade) => sum + trade.pnl, 0) / losses.length).toFixed(2))
      : 0,
    avg_holding_bars: trades.length
      ? Number((trades.reduce((sum, trade) => sum + trade.holding_bars, 0) / trades.length).toFixed(2))
      : 0,
    turnover: Number(turnover.toFixed(4)),
    total_commission: Number(commissionTotal.toFixed(2)),
  }

  return {
    run_id: Math.floor(Math.random() * 100000),
    name: payload.name ?? `${market}/${symbol}`,
    strategy_id: payload.strategy_id ?? null,
    factor_id: null,
    strategy_version_no: null,
    symbols: payload.symbols ?? [],
    status: 'success',
    engine: 'fast(离线)',
    market,
    symbol,
    period,
    params: payload.params ?? {},
    metrics,
    equity_curve: equityCurve,
    trades,
    logs: [
      '离线演示模式：使用内置 JS 向量化引擎，指标口径与后端 FastVectorEngine 一致',
      `K 线区间：${kline.bars[0]?.time} → ${kline.bars[kline.bars.length - 1]?.time}`,
      `成交 ${trades.length} 笔，换手 ${turnover.toFixed(2)}`,
    ],
    error: null,
    duration_ms: Number((performance.now() - started).toFixed(2)),
    created_at: new Date().toISOString(),
  }
}
