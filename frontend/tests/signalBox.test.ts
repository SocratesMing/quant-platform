import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { canShowDesktopToast, electLeader, isSignalBoxShortcut, mergeSignalPages, splitSignalMessage } from '../src/utils/signalBox.ts'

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

describe('mergeSignalPages', () => {
  const base = {
    kind: 'simulation',
    source: 'sim-7',
    title: 't',
    body: 'b',
    created_at: '2026-12-04T10:00:00',
  }

  it('keeps older loaded pages and local read flags when a poll refreshes page one', () => {
    const current = [
      { id: 5, ...base, read_at: '2026-12-04T10:01:00' },
      { id: 4, ...base, read_at: null },
      { id: 3, ...base, read_at: null },
      { id: 2, ...base, read_at: null },
      { id: 1, ...base, read_at: null },
    ]
    const next = [
      { id: 6, ...base, read_at: null },
      { id: 5, ...base, read_at: null },
      { id: 4, ...base, read_at: null },
    ]
    const merged = mergeSignalPages(current, next)
    assert.deepEqual(
      merged.map((item) => item.id),
      [6, 5, 4, 3, 2, 1],
    )
    assert.equal(merged[1].read_at, '2026-12-04T10:01:00')
  })
})

describe('isSignalBoxShortcut', () => {
  const base = { ctrlKey: false, metaKey: false, shiftKey: false, key: 's' }

  it('only matches ctrl/cmd + shift + s', () => {
    assert.equal(isSignalBoxShortcut({ ...base, ctrlKey: true, shiftKey: true, key: 'S' }), true)
    assert.equal(isSignalBoxShortcut({ ...base, metaKey: true, shiftKey: true }), true)
    assert.equal(isSignalBoxShortcut({ ...base, ctrlKey: true, key: 's' }), false)
    assert.equal(isSignalBoxShortcut({ ...base, shiftKey: true }), false)
    assert.equal(isSignalBoxShortcut({ ...base, ctrlKey: true, shiftKey: true, key: 'k' }), false)
  })
})
