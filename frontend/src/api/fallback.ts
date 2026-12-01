import { connectivity, isOffline, type ApiFailure } from './http'

type MockModule = typeof import('./mock')
let mockPromise: Promise<MockModule> | null = null

/** 仅在后端不可达需要离线降级时才按需加载 mock.ts，避免 1,450 行演示代码占用首屏包体。 */
export function loadMock(): Promise<MockModule> {
  if (!mockPromise) {
    mockPromise = import('./mock')
  }
  return mockPromise
}

/**
 * 后端不可达时自动降级到 fallback；业务错误（4xx）与单次超时正常抛出。
 *
 * 离线不是终点：每隔 `OFFLINE_RETRY_MS` 会放行一次真实请求，
 * 后端恢复后由响应拦截器自动切回在线，无需整页刷新。
 */
export async function withFallback<T>(
  call: () => Promise<T>,
  fallback: () => T | Promise<T>,
): Promise<T> {
  if (isOffline() && !connectivity.canRetry()) return await fallback()
  try {
    return await call()
  } catch (error) {
    const failure = error as ApiFailure
    if (failure?.offline) return await fallback()
    throw error
  }
}

export function rejectOfflineWrite(message: string): never {
  throw { message: `${message}（后端不可用）`, offline: true } satisfies ApiFailure
}
