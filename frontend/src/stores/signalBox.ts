import { defineStore } from 'pinia'
import { signalBoxApi } from '@/api'
import type { LocalSignalMessage } from '@/types'
import {
  canShowDesktopToast,
  electLeader,
  mergeSignalPages,
  splitSignalMessage,
  type LeaderState,
} from '@/utils/signalBox'

const POLL_MS = 5000
const LEADER_KEY = 'qp.signalbox.leader'
const DESKTOP_KEY = 'qp.signalbox.desktop'
const TAB_ID = Math.random().toString(36).slice(2, 10)

function readLeader(): LeaderState {
  try {
    const raw = localStorage.getItem(LEADER_KEY)
    if (!raw) return { at: 0, tab: '' }
    const parsed = JSON.parse(raw) as LeaderState
    return { at: Number(parsed.at) || 0, tab: String(parsed.tab ?? '') }
  } catch {
    return { at: 0, tab: '' }
  }
}

function writeLeader(at: number): void {
  try {
    localStorage.setItem(LEADER_KEY, JSON.stringify({ at, tab: TAB_ID }))
  } catch {
    /* localStorage 不可用时退化为每个标签页自弹 */
  }
}

interface SignalBoxState {
  open: boolean
  items: LocalSignalMessage[]
  unread: number
  latestId: number
  hasMore: boolean
  loading: boolean
  ready: boolean
  desktop: boolean
  permission: string
  timer: number | null
  lastUpdatedAt: number | null
  error: string
}

export const useSignalBoxStore = defineStore('signalBox', {
  state: (): SignalBoxState => ({
    open: false,
    items: [],
    unread: 0,
    latestId: 0,
    hasMore: false,
    loading: false,
    ready: false,
    desktop: false,
    permission: 'default',
    timer: null,
    lastUpdatedAt: null,
    error: '',
  }),
  actions: {
    start() {
      if (typeof window === 'undefined' || this.timer !== null) return
      this.desktop = localStorage.getItem(DESKTOP_KEY) === '1'
      this.permission =
        typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
      void this.refresh()
      this.timer = window.setInterval(() => {
        void this.refresh()
      }, POLL_MS)
    },
    stop() {
      if (this.timer !== null) {
        window.clearInterval(this.timer)
        this.timer = null
      }
    },
    setOpen(value: boolean) {
      this.open = value
      if (value) void this.refresh()
    },
    async refresh() {
      if (this.loading) return
      this.loading = true
      try {
        const payload = await signalBoxApi.list({ limit: 50 })
        const fresh = payload.items.filter(
          (item) => item.id > this.latestId && item.read_at === null,
        )
        if (this.ready) fresh.forEach((item) => this.toast(item))
        this.ready = true
        this.items = mergeSignalPages(this.items, payload.items)
        this.unread = payload.unread
        this.hasMore = payload.has_more
        this.lastUpdatedAt = Date.now()
        this.error = ''
        if (payload.items.length) {
          this.latestId = Math.max(...payload.items.map((item) => item.id), this.latestId)
        }
        writeLeader(Date.now())
      } catch (error) {
        this.error = (error as { message?: string }).message ?? '信号盒子刷新失败'
      } finally {
        this.loading = false
      }
    },
    async loadMore() {
      if (!this.items.length || this.loading) return
      const oldest = this.items[this.items.length - 1].id
      const payload = await signalBoxApi.list({ limit: 50, before_id: oldest })
      const known = new Set(this.items.map((item) => item.id))
      this.items = [...this.items, ...payload.items.filter((item) => !known.has(item.id))]
      this.hasMore = payload.has_more
      this.unread = payload.unread
    },
    async markRead(id: number) {
      const result = await signalBoxApi.read({ ids: [id] })
      this.unread = result.unread
      const item = this.items.find((row) => row.id === id)
      if (item && !item.read_at) item.read_at = new Date().toISOString()
    },
    async markAllRead() {
      const result = await signalBoxApi.read({ all: true })
      this.unread = result.unread
      const stamp = new Date().toISOString()
      this.items = this.items.map((item) => ({
        ...item,
        read_at: item.read_at ?? stamp,
      }))
    },
    async enableDesktop(): Promise<boolean> {
      if (typeof Notification === 'undefined') {
        this.permission = 'unsupported'
        this.desktop = false
        return false
      }
      const permission = await Notification.requestPermission()
      this.permission = permission
      this.desktop = permission === 'granted'
      try {
        localStorage.setItem(DESKTOP_KEY, this.desktop ? '1' : '0')
      } catch {
        /* ignore */
      }
      return this.desktop
    },
    toast(item: LocalSignalMessage) {
      if (!canShowDesktopToast(this.desktop, this.permission)) return
      if (!electLeader(Date.now(), readLeader(), TAB_ID)) return
      writeLeader(Date.now())
      const { title, body } = splitSignalMessage(item.body)
      new Notification(title || '量化信号', {
        body: body.slice(0, 200),
        tag: `local-signal-${item.id}`,
      })
    },
  },
})
