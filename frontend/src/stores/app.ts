import { defineStore } from 'pinia'
import { connectivity, probeBackend, systemApi } from '@/api'
import type { SystemInfo } from '@/types'

/** 离线时后台探活间隔（前端顶部离线横幅上的「每 N 秒自动重连」用的就是这个值） */
export const PROBE_INTERVAL_MS = 6000
let bootstrapPromise: Promise<void> | null = null

export const useAppStore = defineStore('app', {
  state: () => ({
    systemInfo: null as SystemInfo | null,
    offline: false,
    loading: false,
    error: '' as string,
    probeTimer: null as ReturnType<typeof setInterval> | null,
    probing: false,
    bootstrapped: false,
  }),
  getters: {
    dataMode: (state) => (state.offline ? '离线演示' : state.systemInfo?.data_mode ?? '未知'),
    primaryDataSource: (state) => state.systemInfo?.primary_data_source ?? 'auto',
    primaryDataSourceLabel: (state) =>
      state.offline ? '本地演示' : state.systemInfo?.primary_data_source_label ?? '智能自动路由',
    adapters: (state) => state.systemInfo?.adapters ?? {},
  },
  actions: {
    async bootstrap() {
      if (this.bootstrapped) return
      if (bootstrapPromise) return bootstrapPromise
      bootstrapPromise = (async () => {
        connectivity.onChange((offline) => {
          this.offline = offline
          this.syncWatcher()
        })
        this.offline = connectivity.offline
        await this.refresh()
        this.syncWatcher()
        // 标签页切回来时立刻探活一次，不必干等定时器
        if (typeof window !== 'undefined') {
          window.addEventListener('focus', () => {
            if (this.offline || !this.systemInfo) void this.probe()
          })
        }
        this.bootstrapped = true
      })()
      try {
        await bootstrapPromise
      } finally {
        bootstrapPromise = null
      }
    },
    /** 离线或系统信息还没拿到（例如后端还在启动）时，保持后台探活。 */
    syncWatcher() {
      if (this.offline || !this.systemInfo) this.watchConnectivity()
      else this.unwatchConnectivity()
    },
    /** 离线期间定时探活，后端一恢复就自动切回真实数据。 */
    watchConnectivity() {
      if (this.probeTimer || typeof window === 'undefined') return
      this.probeTimer = setInterval(() => void this.probe(), PROBE_INTERVAL_MS)
    },
    unwatchConnectivity() {
      if (!this.probeTimer) return
      clearInterval(this.probeTimer)
      this.probeTimer = null
    },
    async probe(): Promise<boolean> {
      if (this.probing) return false
      this.probing = true
      try {
        const ok = await probeBackend()
        if (ok) {
          this.offline = false
          await this.refresh()
        }
        this.syncWatcher()
        return ok
      } finally {
        this.probing = false
      }
    },
    /** force=true 先探活，用于「刷新状态」：后端恢复后立刻用真实数据覆盖演示数据。 */
    async refresh(force = false) {
      this.loading = true
      try {
        if (force) await probeBackend()
        this.systemInfo = await systemApi.info()
        this.error = ''
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.loading = false
        this.syncWatcher()
      }
    },
  },
})
