/**
 * 行情快照缓存：把上一份成功数据留在 localStorage。
 *
 * 行情中心的几个区块取数动辄十几秒。有了这份快照，刷新页面或重新打开
 * 行情中心时可以先渲染上次的数据（页面上有「数据时间」标签），再由请求
 * 把新值覆盖上来，避免每次都只看到「正在获取…」的骨架屏。
 */
interface CacheEnvelope<T> {
  savedAt: number
  value: T
}

export interface SnapshotCacheHit<T> {
  value: T
  savedAt: number
}

export function readSnapshot<T>(key: string, maxAgeMs: number): SnapshotCacheHit<T> | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const parsed = JSON.parse(raw) as CacheEnvelope<T>
    if (!parsed || typeof parsed.savedAt !== 'number' || parsed.value === undefined) return null
    if (Date.now() - parsed.savedAt > maxAgeMs) {
      window.localStorage.removeItem(key)
      return null
    }
    return { value: parsed.value, savedAt: parsed.savedAt }
  } catch {
    return null
  }
}

export function writeSnapshot<T>(key: string, value: T): void {
  if (typeof window === 'undefined') return
  try {
    const envelope: CacheEnvelope<T> = { savedAt: Date.now(), value }
    window.localStorage.setItem(key, JSON.stringify(envelope))
  } catch {
    /* 容量不足或隐私模式：放弃持久化，内存缓存仍然有效 */
  }
}
