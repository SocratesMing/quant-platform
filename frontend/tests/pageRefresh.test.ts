import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'
import {
  refreshRegisteredPage,
  registerPageRefresh,
  resetPageRefreshHandlers,
} from '../src/utils/pageRefresh.ts'

afterEach(() => {
  resetPageRefreshHandlers()
})

describe('page refresh registry', () => {
  it('refreshes the active page exactly once until its registration is released', async () => {
    let calls = 0
    const release = registerPageRefresh(async () => {
      calls += 1
    })

    const first = await refreshRegisteredPage()
    release()
    const second = await refreshRegisteredPage()

    assert.equal(calls, 1)
    assert.deepEqual(
      { total: first.total, succeeded: first.succeeded, failed: first.failed },
      { total: 1, succeeded: 1, failed: 0 },
    )
    assert.deepEqual(
      { total: second.total, succeeded: second.succeeded, failed: second.failed },
      { total: 0, succeeded: 0, failed: 0 },
    )
  })

  it('keeps refreshing other page handlers when one handler fails', async () => {
    let completed = 0
    const releaseQuote = registerPageRefresh(async () => {
      throw new Error('行情刷新失败')
    })
    const releaseOrders = registerPageRefresh(async () => {
      completed += 1
    })

    const result = await refreshRegisteredPage()
    releaseQuote()
    releaseOrders()

    assert.equal(completed, 1)
    assert.equal(result.total, 2)
    assert.equal(result.succeeded, 1)
    assert.equal(result.failed, 1)
    assert.deepEqual(result.errors, ['行情刷新失败'])
  })
})
