import type { BondYieldPoint, KlineBar } from '@/types'

export interface BondTenorPair {
  tenor_years: number
  label: string
  china_yield_pct: number | null
  china_change_bps: number | null
  us_yield_pct: number | null
  us_change_bps: number | null
  cross_market_bps: number | null
}

export interface YieldHistorySummary {
  asOf: string
  latest: number | null
  dayChangeBps: number | null
  periodChangeBps: number | null
  rangeHigh: number | null
  rangeLow: number | null
}

export function bpsText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '--'
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)} bp`
}

export function pairBondTenors(
  chinaPoints: BondYieldPoint[],
  usPoints: BondYieldPoint[],
): BondTenorPair[] {
  const china = new Map(chinaPoints.map((point) => [point.tenor_years, point]))
  const us = new Map(usPoints.map((point) => [point.tenor_years, point]))
  const tenors = [...new Set([...china.keys(), ...us.keys()])].sort((a, b) => a - b)
  return tenors.map((tenor) => {
    const chinaPoint = china.get(tenor)
    const usPoint = us.get(tenor)
    const chinaYield = chinaPoint?.yield_pct ?? null
    const usYield = usPoint?.yield_pct ?? null
    const crossMarket =
      chinaYield !== null && usYield !== null
        ? Number(((usYield - chinaYield) * 100).toFixed(2))
        : null
    return {
      tenor_years: tenor,
      label: chinaPoint?.label ?? usPoint?.label ?? `${tenor}Y`,
      china_yield_pct: chinaYield,
      china_change_bps: chinaPoint?.change_bps ?? null,
      us_yield_pct: usYield,
      us_change_bps: usPoint?.change_bps ?? null,
      cross_market_bps: crossMarket,
    }
  })
}

export function yieldHistorySummary(bars: KlineBar[]): YieldHistorySummary {
  if (!bars.length) {
    return {
      asOf: '',
      latest: null,
      dayChangeBps: null,
      periodChangeBps: null,
      rangeHigh: null,
      rangeLow: null,
    }
  }
  const latest = bars[bars.length - 1]
  const previous = bars[bars.length - 2]
  return {
    asOf: latest.time,
    latest: latest.close,
    dayChangeBps: previous
      ? Number(((latest.close - previous.close) * 100).toFixed(2))
      : null,
    periodChangeBps: Number(((latest.close - bars[0].close) * 100).toFixed(2)),
    rangeHigh: Math.max(...bars.map((bar) => bar.high)),
    rangeLow: Math.min(...bars.map((bar) => bar.low)),
  }
}
