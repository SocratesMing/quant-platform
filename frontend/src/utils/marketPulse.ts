export interface MarketPulseQuote {
  symbol: string
  name: string
  change_pct: number
}

export interface MarketPulseSummary<T extends MarketPulseQuote> {
  up: number
  down: number
  flat: number
  total: number
  upPct: number
  downPct: number
  average: number
  leader: T | undefined
}

export function summarizeMarketPulse<T extends MarketPulseQuote>(
  quotes: T[],
): MarketPulseSummary<T> {
  const up = quotes.filter((quote) => quote.change_pct > 0).length
  const down = quotes.filter((quote) => quote.change_pct < 0).length
  const total = quotes.length
  const average = total
    ? quotes.reduce((sum, quote) => sum + quote.change_pct, 0) / total
    : 0
  return {
    up,
    down,
    flat: total - up - down,
    total,
    upPct: total ? (up / total) * 100 : 0,
    downPct: total ? (down / total) * 100 : 0,
    average,
    leader: [...quotes].sort((left, right) => right.change_pct - left.change_pct)[0],
  }
}
