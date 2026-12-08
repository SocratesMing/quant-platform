import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  filterAgentSessions,
  isAbortError,
  plainTextPreview,
  shouldFollowLatest,
} from '../src/utils/agentView.ts'
import type { AgentSessionSummary } from '../src/types/index.ts'

const sessions: AgentSessionSummary[] = [
  {
    id: 1,
    thread_id: 'thread-a',
    title: '双均线趋势策略',
    market: 'a_share',
    symbol: '000001',
    period: '1d',
    mode: 'llm',
    turn_count: 2,
    preview: '生成并回测了双均线策略',
    created_at: '2026-11-30T09:00:00',
    updated_at: '2026-11-30T09:10:00',
  },
  {
    id: 2,
    thread_id: 'thread-b',
    title: 'EURUSD RSI 反转',
    market: 'forex',
    symbol: 'EURUSD',
    period: '60m',
    mode: 'llm',
    turn_count: 1,
    preview: '等待补充止损参数',
    created_at: '2026-11-29T09:00:00',
    updated_at: '2026-11-29T09:10:00',
  },
]

describe('agent view helpers', () => {
  it('filters sessions by title, symbol and preview without changing order', () => {
    assert.deepEqual(filterAgentSessions(sessions, 'rsi').map((item) => item.id), [2])
    assert.deepEqual(filterAgentSessions(sessions, '000001').map((item) => item.id), [1])
    assert.deepEqual(filterAgentSessions(sessions, '止损').map((item) => item.id), [2])
    assert.deepEqual(filterAgentSessions(sessions, '').map((item) => item.id), [1, 2])
  })

  it('recognizes request aborts separately from real failures', () => {
    assert.equal(isAbortError({ name: 'AbortError' }), true)
    assert.equal(isAbortError(new Error('aborted by user')), false)
  })

  it('only auto-follows when the reader is near the latest message', () => {
    assert.equal(shouldFollowLatest(880, 1000, 100), true)
    assert.equal(shouldFollowLatest(620, 1000, 100), false)
  })

  it('renders readable session previews without raw markdown markers', () => {
    assert.equal(
      plainTextPreview('**策略思路**：`RSI` 超卖反转\n\n等待回测结果'),
      '策略思路：RSI 超卖反转 等待回测结果',
    )
  })
})
