import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { barTime, clockText, compact, dateOnly, dateTime, fmt, pct } from '../src/utils/format.ts'
import { readSnapshot, writeSnapshot } from '../src/utils/snapshotCache.ts'

describe('format utilities', () => {
  it('formats numbers, percentages and compact amounts', () => {
    assert.equal(fmt(12.345, 2), '12.35')
    assert.equal(fmt(null), '--')
    assert.equal(pct(2.5), '+2.50%')
    assert.equal(pct(-1.25), '-1.25%')
    assert.equal(compact(125_000_000), '1.25 亿')
    assert.equal(compact(35_000), '3.50 万')
  })

  it('normalizes ISO timestamps without timezone shift', () => {
    assert.equal(dateTime('2026-11-26T15:00:00+08:00'), '2026-11-26 15:00:00')
    assert.equal(dateOnly('2026-11-26T09:26:00+08:00'), '2026-11-26')
    assert.equal(barTime('2026-11-26T00:00'), '2026-11-26')
    assert.equal(barTime('2026-11-26T09:35'), '2026-11-26 09:35')
    assert.equal(clockText('092500'), '09:25:00')
  })
})

describe('snapshotCache', () => {
  it('persists, reads fresh values, and evicts expired entries', () => {
    const bag = new Map<string, string>()
    const fakeWindow = {
      localStorage: {
        getItem: (k: string) => bag.get(k) ?? null,
        setItem: (k: string, v: string) => {
          bag.set(k, v)
        },
        removeItem: (k: string) => {
          bag.delete(k)
        },
      },
    }
    ;(globalThis as unknown as { window?: typeof fakeWindow }).window = fakeWindow
    try {
      writeSnapshot('test:quote', { price: 12.45 })
      const hit = readSnapshot<{ price: number }>('test:quote', 60_000)
      assert.ok(hit)
      assert.equal(hit.value.price, 12.45)

      bag.set('test:expired', JSON.stringify({ savedAt: Date.now() - 10_000, value: { price: 1 } }))
      assert.equal(readSnapshot('test:expired', 1_000), null)
      assert.equal(bag.has('test:expired'), false)

      bag.set('test:broken', '{not-json')
      assert.equal(readSnapshot('test:broken', 60_000), null)
    } finally {
      delete (globalThis as unknown as { window?: typeof fakeWindow }).window
    }
  })
})
