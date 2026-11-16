import { defineStore } from 'pinia'
import type { MarketKey, OrderBookResponse, QuoteSnapshot } from '@/types'

type RealtimeStatus = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'offline'

interface Subscription {
  market: MarketKey
  symbol: string
  count: number
}

interface BookSubscription {
  market: MarketKey
  symbol: string
  depth: number
  count: number
}

interface StreamPayload {
  type: string
  market?: MarketKey
  data?: Array<QuoteSnapshot | OrderBookResponse>
  message?: string
}

const subscriptions = new Map<string, Subscription>()
const bookSubscriptions = new Map<string, BookSubscription>()
let socket: WebSocket | null = null
let reconnectTimer: number | null = null
let syncTimer: number | null = null
let heartbeatTimer: number | null = null
let disconnectTimer: number | null = null
let reconnectAttempts = 0
let lastMessageAt = 0
let networkListening = false

function keyOf(market: MarketKey, symbol: string) {
  return `${market}:${symbol.toUpperCase()}`
}

function hasSubscriptions() {
  return subscriptions.size > 0 || bookSubscriptions.size > 0
}

export const useRealtimeStore = defineStore('realtime', {
  state: () => ({
    quotes: {} as Record<string, QuoteSnapshot>,
    orderbooks: {} as Record<string, OrderBookResponse>,
    status: 'idle' as RealtimeStatus,
    error: '',
    lastUpdated: '',
  }),
  getters: {
    quoteFor: (state) => (market: MarketKey, symbol: string) =>
      state.quotes[keyOf(market, symbol)] ?? null,
    bookFor: (state) => (market: MarketKey, symbol: string) =>
      state.orderbooks[keyOf(market, symbol)] ?? null,
  },
  actions: {
    clearTimers() {
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      if (syncTimer !== null) window.clearTimeout(syncTimer)
      if (disconnectTimer !== null) window.clearTimeout(disconnectTimer)
      reconnectTimer = null
      syncTimer = null
      disconnectTimer = null
    },
    ensureConnection() {
      if (typeof window === 'undefined') return
      if (!networkListening) {
        networkListening = true
        window.addEventListener('online', () => {
          if (hasSubscriptions()) this.ensureConnection()
        })
      }
      if (navigator.onLine === false) {
        this.status = 'offline'
        return
      }
      if (
        socket &&
        (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)
      ) {
        return
      }
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      reconnectTimer = null
      this.status = reconnectAttempts ? 'reconnecting' : 'connecting'
      this.error = ''
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
      socket = new WebSocket(`${protocol}://${location.host}/api/v1/ws/quotes?wait=1&interval=2`)

      socket.onopen = () => {
        reconnectAttempts = 0
        lastMessageAt = Date.now()
        this.status = 'open'
        this.error = ''
        this.flushSubscriptions()
        this.startHeartbeat()
      }
      socket.onmessage = (event) => this.handleMessage(event)
      socket.onerror = () => {
        this.error = '实时行情连接异常'
      }
      socket.onclose = () => {
        socket = null
        this.stopHeartbeat()
        if (!hasSubscriptions()) {
          this.status = 'idle'
          return
        }
        reconnectAttempts += 1
        this.status = navigator.onLine === false ? 'offline' : 'reconnecting'
        const delay =
          Math.min(30_000, 1000 * 2 ** Math.min(reconnectAttempts - 1, 5)) +
          Math.random() * 500
        reconnectTimer = window.setTimeout(() => this.ensureConnection(), delay)
      }
    },
    startHeartbeat() {
      this.stopHeartbeat()
      heartbeatTimer = window.setInterval(() => {
        if (!socket || socket.readyState !== WebSocket.OPEN) return
        if (Date.now() - lastMessageAt > 45_000) {
          socket.close()
          return
        }
        socket.send(JSON.stringify({ type: 'ping' }))
      }, 20_000)
    },
    stopHeartbeat() {
      if (heartbeatTimer !== null) window.clearInterval(heartbeatTimer)
      heartbeatTimer = null
    },
    scheduleSync() {
      if (syncTimer !== null) window.clearTimeout(syncTimer)
      syncTimer = window.setTimeout(() => {
        syncTimer = null
        this.flushSubscriptions()
      }, 60)
    },
    flushSubscriptions() {
      if (!socket || socket.readyState !== WebSocket.OPEN) return
      const grouped = new Map<MarketKey, string[]>()
      for (const subscription of subscriptions.values()) {
        const symbols = grouped.get(subscription.market) ?? []
        if (!symbols.some((item) => item.toUpperCase() === subscription.symbol.toUpperCase())) {
          symbols.push(subscription.symbol)
        }
        grouped.set(subscription.market, symbols)
      }
      const books = new Map<MarketKey, Array<{ symbol: string; depth: number }>>()
      for (const subscription of bookSubscriptions.values()) {
        const items = books.get(subscription.market) ?? []
        if (!items.some((item) => item.symbol.toUpperCase() === subscription.symbol.toUpperCase())) {
          items.push({ symbol: subscription.symbol, depth: subscription.depth })
        }
        books.set(subscription.market, items)
      }
      socket.send(
        JSON.stringify({
          type: 'set',
          subscriptions: [...grouped].map(([market, symbols]) => ({ market, symbols })),
          orderbooks: [...books].flatMap(([market, items]) =>
            items.map((item) => ({ market, ...item })),
          ),
        }),
      )
    },
    handleMessage(event: MessageEvent<string>) {
      lastMessageAt = Date.now()
      let payload: StreamPayload
      try {
        payload = JSON.parse(event.data) as StreamPayload
      } catch {
        return
      }
      if (payload.type === 'quotes' && payload.data?.length) {
        for (const quote of payload.data) {
          if ('price' in quote) {
            this.quotes[keyOf(quote.market, quote.symbol)] = quote
          }
        }
        this.lastUpdated = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      } else if (payload.type === 'orderbook' && payload.data?.length) {
        for (const book of payload.data) {
          if ('bids' in book) {
            this.orderbooks[keyOf(book.market, book.symbol)] = book
          }
        }
        this.lastUpdated = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      } else if (payload.type === 'error') {
        this.error = payload.message ?? '实时行情订阅失败'
      }
    },
    subscribe(market: MarketKey, symbol: string) {
      const key = keyOf(market, symbol)
      const existing = subscriptions.get(key)
      if (existing) existing.count += 1
      else subscriptions.set(key, { market, symbol, count: 1 })
      if (disconnectTimer !== null) window.clearTimeout(disconnectTimer)
      disconnectTimer = null
      reconnectAttempts = 0
      this.ensureConnection()
      this.scheduleSync()

      let active = true
      return () => {
        if (!active) return
        active = false
        const current = subscriptions.get(key)
        if (!current) return
        current.count -= 1
        if (current.count <= 0) subscriptions.delete(key)
        this.scheduleSync()
        if (hasSubscriptions()) return
        if (disconnectTimer !== null) window.clearTimeout(disconnectTimer)
        disconnectTimer = window.setTimeout(() => {
          if (hasSubscriptions()) return
          this.clearTimers()
          socket?.close(1000, 'no subscribers')
          socket = null
          this.status = 'idle'
        }, 5000)
      }
    },
    subscribeOrderbook(market: MarketKey, symbol: string, depth = 5) {
      const key = keyOf(market, symbol)
      const existing = bookSubscriptions.get(key)
      if (existing) existing.count += 1
      else bookSubscriptions.set(key, { market, symbol, depth, count: 1 })
      if (disconnectTimer !== null) window.clearTimeout(disconnectTimer)
      disconnectTimer = null
      reconnectAttempts = 0
      this.ensureConnection()
      this.scheduleSync()

      let active = true
      return () => {
        if (!active) return
        active = false
        const current = bookSubscriptions.get(key)
        if (!current) return
        current.count -= 1
        if (current.count <= 0) bookSubscriptions.delete(key)
        this.scheduleSync()
        if (hasSubscriptions()) return
        if (disconnectTimer !== null) window.clearTimeout(disconnectTimer)
        disconnectTimer = window.setTimeout(() => {
          if (hasSubscriptions()) return
          this.clearTimers()
          socket?.close(1000, 'no subscribers')
          socket = null
          this.status = 'idle'
        }, 5000)
      }
    },
  },
})
