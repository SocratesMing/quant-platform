import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { summarizeMarketPulse } from '../src/utils/marketPulse.ts'

describe('market pulse summary', () => {
  it('uses breadth as the primary snapshot metric and keeps the average as context', () => {
    const pulse = summarizeMarketPulse([
      { symbol: 'A', name: '上涨样本', change_pct: 2 },
      { symbol: 'B', name: '下跌样本', change_pct: -1 },
      { symbol: 'C', name: '平盘样本', change_pct: 0 },
    ])

    assert.equal(pulse.total, 3)
    assert.equal(pulse.up, 1)
    assert.equal(pulse.down, 1)
    assert.equal(pulse.flat, 1)
    assert.ok(Math.abs(pulse.upPct - 33.33333333333333) < 1e-9)
    assert.ok(Math.abs(pulse.average - 0.3333333333333333) < 1e-9)
    assert.equal(pulse.leader?.symbol, 'A')
  })

  it('returns an empty state without inventing a flat market', () => {
    const pulse = summarizeMarketPulse([])

    assert.equal(pulse.total, 0)
    assert.equal(pulse.upPct, 0)
    assert.equal(pulse.average, 0)
    assert.equal(pulse.leader, undefined)
  })
})
