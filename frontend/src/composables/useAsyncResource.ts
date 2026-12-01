/**
 * 统一异步资源 Composable：封装 SWR 缓存、请求序号防竞态、独立 loading/refreshing 状态。
 */
import { onUnmounted, ref, type Ref } from 'vue'
import { readSnapshot, writeSnapshot } from '@/utils/snapshotCache'

const MEMORY_STORE = new Map<string, unknown>()
const DEFAULT_MAX_MEMORY_ENTRIES = 120

function setBoundedMemory(key: string, value: unknown, maxEntries = DEFAULT_MAX_MEMORY_ENTRIES): void {
  if (MEMORY_STORE.has(key)) MEMORY_STORE.delete(key)
  MEMORY_STORE.set(key, value)
  if (MEMORY_STORE.size > maxEntries) {
    const oldest = MEMORY_STORE.keys().next().value
    if (oldest !== undefined) MEMORY_STORE.delete(oldest)
  }
}

export function clearAsyncResourceCache(prefix?: string): void {
  if (!prefix) {
    MEMORY_STORE.clear()
    return
  }
  for (const key of [...MEMORY_STORE.keys()]) {
    if (key.startsWith(prefix)) MEMORY_STORE.delete(key)
  }
}

export interface AsyncResourceOptions<T> {
  /** 内存缓存最大条目数（全局 LRU） */
  maxMemoryEntries?: number
  /** 启用 localStorage 持久化快照的过期时长（ms）；不传则仅内存缓存 */
  persistMaxAgeMs?: number
  /** 当缓存未命中时是否在发起新请求前清空旧值 */
  resetOnMiss?: boolean
  /** 默认错误文案 */
  fallbackError?: string
  /** 成功回调 */
  onSuccess?: (value: T) => void
}

export interface AsyncResourceReturn<T> {
  data: Ref<T | null>
  loading: Ref<boolean>
  refreshing: Ref<boolean>
  error: Ref<string>
  hydrate: (cacheKey: string) => T | null
  execute: (cacheKey: string, fetcher: () => Promise<T>) => Promise<T | null>
  invalidate: () => void
}

export function useAsyncResource<T>(
  options: AsyncResourceOptions<T> = {},
): AsyncResourceReturn<T> {
  const data = ref<T | null>(null) as Ref<T | null>
  const loading = ref(false)
  const refreshing = ref(false)
  const error = ref('')
  let activeRequestId = 0

  function readCached(cacheKey: string): T | null {
    if (!cacheKey) return null
    if (MEMORY_STORE.has(cacheKey)) {
      return MEMORY_STORE.get(cacheKey) as T
    }
    if (options.persistMaxAgeMs && options.persistMaxAgeMs > 0) {
      const hit = readSnapshot<T>(cacheKey, options.persistMaxAgeMs)
      if (hit) {
        setBoundedMemory(cacheKey, hit.value, options.maxMemoryEntries)
        return hit.value
      }
    }
    return null
  }

  function hydrate(cacheKey: string): T | null {
    const hit = readCached(cacheKey)
    if (hit !== null) {
      data.value = hit
    } else if (options.resetOnMiss) {
      data.value = null
    }
    return hit
  }

  async function execute(cacheKey: string, fetcher: () => Promise<T>): Promise<T | null> {
    const requestId = ++activeRequestId
    const cached = hydrate(cacheKey)
    const hasData = cached !== null || data.value !== null
    loading.value = !hasData
    refreshing.value = hasData
    error.value = ''

    try {
      const fresh = await fetcher()
      if (requestId !== activeRequestId) return null
      data.value = fresh
      if (cacheKey) {
        setBoundedMemory(cacheKey, fresh, options.maxMemoryEntries)
        if (options.persistMaxAgeMs && options.persistMaxAgeMs > 0) {
          writeSnapshot(cacheKey, fresh)
        }
      }
      options.onSuccess?.(fresh)
      return fresh
    } catch (err) {
      if (requestId === activeRequestId) {
        error.value = (err as { message?: string }).message ?? options.fallbackError ?? '数据加载失败'
      }
      return null
    } finally {
      if (requestId === activeRequestId) {
        loading.value = false
        refreshing.value = false
      }
    }
  }

  function invalidate(): void {
    activeRequestId += 1
  }

  onUnmounted(invalidate)

  return {
    data,
    loading,
    refreshing,
    error,
    hydrate,
    execute,
    invalidate,
  }
}
