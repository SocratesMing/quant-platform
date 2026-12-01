import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  bpsText,
  pairBondTenors,
  yieldHistorySummary,
} from '../src/utils/bondYields.ts'
import type { BondYieldPoint } from '../src/types/index.ts'

function point(
  tenor: number,
  current: number,
  change: number,
): BondYieldPoint {
  return {
    tenor_years: tenor,
    label: `${tenor}Y`,
    yield_pct: current,
    previous_yield_pct: current - change / 100,
    change_bps: change,
  }
}

describe('bond yield helpers', () => {
  it('formats basis-point changes with a sign', () => {
    assert.equal(bpsText(3), '+3.00 bp')
    assert.equal(bpsText(-1.25), '-1.25 bp')
    assert.equal(bpsText(null), '--')
  })

  it('aligns tenors and calculates the US-China spread in basis points', () => {
    const china: BondYieldPoint[] = [point(2, 1.2, -1), point(10, 1.58, -2)]
    const us: BondYieldPoint[] = [point(2, 4.74, 5), point(10, 4.93, -1)]

    const rows = pairBondTenors(china, us)

    assert.equal(rows.length, 2)
    assert.equal(rows[1].label, '10Y')
    assert.equal(rows[1].china_yield_pct, 1.58)
    assert.equal(rows[1].us_yield_pct, 4.93)
    assert.equal(rows[1].cross_market_bps, 335)
  })

  it('summarizes the latest and range values from yield candles', () => {
    const summary = yieldHistorySummary([
      { time: '2026-11-28', open: 1.61, high: 1.63, low: 1.6, close: 1.62, volume: 0, amount: 0, open_interest: 0 },
      { time: '2026-11-30', open: 1.61, high: 1.64, low: 1.57, close: 1.59, volume: 0, amount: 0, open_interest: 0 },
    ])

    assert.equal(summary.asOf, '2026-11-30')
    assert.equal(summary.latest, 1.59)
    assert.equal(summary.dayChangeBps, -3)
    assert.equal(summary.periodChangeBps, -3)
    assert.equal(summary.rangeHigh, 1.64)
    assert.equal(summary.rangeLow, 1.57)
  })
})
