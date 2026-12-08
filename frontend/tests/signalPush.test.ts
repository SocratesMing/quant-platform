import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  describeSignalPush,
  signalPushFeedback,
} from '../src/utils/signalPush.ts'

describe('manual signal push safety', () => {
  it('describes the default resend as no reevaluation and no new orders', () => {
    const plan = describeSignalPush('收盘', 'resend')

    assert.equal(plan.confirmText, '仅补发信号')
    assert.match(plan.message, /不重新求值/)
    assert.match(plan.message, /不会产生新订单/)
    assert.match(plan.message, /已启用渠道/)
    assert.doesNotMatch(plan.message, /可能产生新订单/)
  })

  it('warns that reevaluation can create orders before sending externally', () => {
    const plan = describeSignalPush('收盘', 'reevaluate')

    assert.equal(plan.confirmText, '重跑并发送')
    assert.match(plan.message, /重新运行当前策略/)
    assert.match(plan.message, /可能产生新订单/)
    assert.match(plan.message, /已启用的外部渠道/)
  })

  it('reports channel failures with warning or error instead of success', () => {
    assert.equal(
      signalPushFeedback({ dispatched: true, reason: 'sent' }).type,
      'success',
    )
    assert.equal(
      signalPushFeedback({ dispatched: false, reason: 'partial_failure' }).type,
      'warning',
    )
    assert.equal(
      signalPushFeedback({ dispatched: false, reason: 'failed' }).type,
      'error',
    )
    assert.equal(
      signalPushFeedback({ dispatched: false, reason: 'no_channels' }).type,
      'warning',
    )
  })
})
