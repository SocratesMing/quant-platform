import type { MarketKey, Period } from '@/types'

export interface DatasetRef {
  market: MarketKey
  symbol: string
  period: Period
  adjust: string
}

export interface DatasetChangeEvent {
  seq: number
  job_id: string
  dataset: DatasetRef
  revision: number
  changed_at: string
}

type Listener = (event: DatasetChangeEvent) => void

const listeners = new Set<Listener>()
let source: EventSource | null = null

/** 全站只建立一条 SSE；EventSource 自带断线重连和 Last-Event-ID。 */
export function startDataEvents() {
  if (source || typeof window === 'undefined') return
  source = new EventSource('/api/v1/sync/events')
  source.addEventListener('dataset.changed', (raw) => {
    try {
      const event = JSON.parse((raw as MessageEvent<string>).data) as DatasetChangeEvent
      listeners.forEach((listener) => listener(event))
    } catch {
      // 忽略无法解析的事件，下一次 REST 请求仍会拿到最新快照。
    }
  })
}

export function onDatasetChange(listener: Listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function matchesDataset(event: DatasetChangeEvent, expected: DatasetRef) {
  return (
    event.dataset.market === expected.market &&
    event.dataset.symbol.toUpperCase() === expected.symbol.toUpperCase() &&
    event.dataset.period === expected.period &&
    event.dataset.adjust === expected.adjust
  )
}
