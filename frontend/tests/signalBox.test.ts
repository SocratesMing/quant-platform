import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { canShowDesktopToast, electLeader, splitSignalMessage } from '../src/utils/signalBox.ts'

describe('signal box helpers', () => {
  it('splits the first bracketed line as title and keeps body newlines', () => {
    const { title, body } = splitSignalMessage(
      '【尾盘强势·三日持有 · 收盘】2026-12-04\n600176 中国巨石：持有\n  └ 成本 30.00',
    )
    assert.equal(title, '尾盘强势·三日持有 · 收盘')
    assert.equal(body, '600176 中国巨石：持有\n  └ 成本 30.00')
  })

  it('elects a single leader tab for desktop toasts', () => {
    assert.equal(electLeader(20_000, { at: 19_000, tab: 'a' }, 'a'), true)
    assert.equal(electLeader(20_000, { at: 19_000, tab: 'b' }, 'a'), false)
    assert.equal(electLeader(20_000, { at: 0, tab: 'b' }, 'a'), true)
  })

  it('never toasts when the switch is off or permission is denied', () => {
    assert.equal(canShowDesktopToast(true, 'granted'), true)
    assert.equal(canShowDesktopToast(true, 'denied'), false)
    assert.equal(canShowDesktopToast(true, 'default'), false)
    assert.equal(canShowDesktopToast(false, 'granted'), false)
  })
})
