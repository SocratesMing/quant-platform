/**
 * 行情中心 A 股全景共享数据源。
 *
 * 核心指数与板块/涨停池是两个独立区块，但都依赖同一个较慢的
 * `GET /ashare/overview`。这里用模块级单例把请求、加载态和 60 秒刷新
 * 任务收敛成一份，避免两个组件各发一次请求、各自注册刷新任务。
 */
import { computed, ref } from 'vue'
import { ashareApi } from '@/api'
import { markRefreshed, registerRefresh } from '@/utils/refreshScheduler'
import { readSnapshot, writeSnapshot } from '@/utils/snapshotCache'
import type { AshareOverview } from '@/types'

const REFRESH_KEY = 'ashare:overview'
const REFRESH_INTERVAL_MS = 60_000
/** 刷新页面后仍先渲染的旧快照；随后由新请求覆盖，避免每次进来都只剩骨架屏。 */
const STORAGE_KEY = 'qp:ashare:overview'
const STORAGE_MAX_AGE_MS = 30 * 60_000

/** 结构对不上（旧版本遗留 / 手改过）就丢弃，避免脏缓存把面板打崩。 */
function restoredOverview() {
  const hit = readSnapshot<AshareOverview>(STORAGE_KEY, STORAGE_MAX_AGE_MS)
  return hit && Array.isArray(hit.value?.indices) ? hit : null
}

const restored = restoredOverview()
const data = ref<AshareOverview | null>(restored?.value ?? null)
const loading = ref(false)
const error = ref('')
const loadedAt = ref(restored?.savedAt ?? 0)
const firstLoading = computed(() => loading.value && !data.value)

let pending: Promise<void> | null = null
let consumers = 0
let stopRefresh: (() => void) | null = null

/** 核心指数整块缺失 = 整体取数失败（网络 / 代理问题），值得隔十几秒再补几次。 */
const RETRY_DELAY_MS = 15_000
const MAX_AUTO_RETRIES = 3
let retryTimer: number | null = null
let autoRetries = 0

function clearRetry(): void {
  autoRetries = 0
  if (retryTimer !== null) {
    window.clearTimeout(retryTimer)
    retryTimer = null
  }
}

function scheduleRetry(): void {
  if (typeof window === 'undefined' || autoRetries >= MAX_AUTO_RETRIES) return
  autoRetries += 1
  if (retryTimer !== null) window.clearTimeout(retryTimer)
  retryTimer = window.setTimeout(() => {
    retryTimer = null
    void load()
  }, RETRY_DELAY_MS)
}

async function load(): Promise<void> {
  if (pending) return pending
  loading.value = true
  pending = (async () => {
    try {
      const payload = await ashareApi.overview({ limit_up_limit: 80, sector_limit: 40 })
      data.value = payload
      error.value = ''
      loadedAt.value = Date.now()
      writeSnapshot(STORAGE_KEY, payload)
      if (payload.indices?.length) clearRetry()
      else scheduleRetry()
    } catch (err) {
      error.value = (err as { message?: string }).message ?? 'A 股市场全景加载失败'
      scheduleRetry()
    } finally {
      loading.value = false
      pending = null
    }
  })()
  return pending
}

/**
 * 数据仍在 60 秒内时直接复用，避免切回页签就重新拉一次慢接口。
 * 只有核心指数整块丢失（整体失败）才立刻补一次；单个区块降级等定时刷新即可。
 */
function ensure(force = false): Promise<void> {
  const missingCore = !data.value?.indices?.length
  if (force || !data.value || missingCore || Date.now() - loadedAt.value > REFRESH_INTERVAL_MS) {
    return load()
  }
  return Promise.resolve()
}

async function manualRefresh(): Promise<void> {
  await load()
  markRefreshed(REFRESH_KEY)
}

/** 引用计数：第一个区块挂载时注册刷新任务，最后一个卸载时停止。 */
function acquire(): void {
  consumers += 1
  if (consumers === 1) {
    stopRefresh = registerRefresh(REFRESH_KEY, () => load(), {
      intervalMs: REFRESH_INTERVAL_MS,
    })
  }
}

function release(): void {
  consumers = Math.max(0, consumers - 1)
  if (consumers === 0) {
    stopRefresh?.()
    stopRefresh = null
  }
}

export function useAshareOverview() {
  return {
    data,
    loading,
    error,
    firstLoading,
    load,
    ensure,
    manualRefresh,
    acquire,
    release,
  }
}
