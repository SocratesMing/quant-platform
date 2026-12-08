import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { freshnessText } from '../src/utils/freshness.ts'

describe('freshness labels', () => {
  const now = Date.UTC(2026, 11, 8, 2, 0, 0)

  it('distinguishes waiting, recent and minute-level updates', () => {
    assert.equal(freshnessText(null, now), '等待更新')
    assert.equal(freshnessText(now - 4_000, now), '刚刚更新')
    assert.equal(freshnessText(now - 125_000, now), '2 分钟前更新')
  })

  it('marks updates older than one hour as stale', () => {
    const label = freshnessText(now - 2 * 60 * 60 * 1000, now)

    assert.equal(label, '数据已过期')
  })
})
