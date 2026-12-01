import axios, { type AxiosInstance } from 'axios'

/** 离线后多久允许再真实探活一次（期间请求直接走 mock，避免每个请求都白等超时）。 */
export const OFFLINE_RETRY_MS = 8000

/** 全局离线标记：后端不可达时，所有 api 自动切换到内置 mock。 */
export const connectivity = {
  offline: false,
  lastError: '' as string,
  retryAt: 0,
  listeners: new Set<(offline: boolean) => void>(),
  markOffline(error: unknown) {
    const message = error instanceof Error ? error.message : String(error)
    this.retryAt = Date.now() + OFFLINE_RETRY_MS
    if (!this.offline) {
      this.offline = true
      this.lastError = message
      this.listeners.forEach((fn) => fn(true))
    }
  },
  markOnline() {
    this.retryAt = 0
    if (this.offline) {
      this.offline = false
      this.lastError = ''
      this.listeners.forEach((fn) => fn(false))
    }
  },
  /** 离线时是否已经过了重试窗口（过了就放行一次真实请求）。 */
  canRetry() {
    return !this.offline || Date.now() >= this.retryAt
  },
  onChange(fn: (offline: boolean) => void) {
    this.listeners.add(fn)
    return () => this.listeners.delete(fn)
  },
}

export const http: AxiosInstance = axios.create({
  baseURL: '/api/v1',
  timeout: 30_000,
})

http.interceptors.response.use(
  (response) => {
    connectivity.markOnline()
    return response
  },
  (error) => Promise.reject(error),
)

export interface ApiFailure {
  message: string
  status?: number
  offline: boolean
}

/** 后端进程不可达时，反向代理返回的状态码（nginx 多为 502/504，Vite 开发代理是 500 + 空响应体）。 */
const GATEWAY_ERROR_STATUS = new Set([502, 503, 504])

/** 响应体是不是空的（代理转发失败时通常没有 body）。 */
function isBlankBody(data: unknown): boolean {
  if (data === undefined || data === null) return true
  if (typeof data === 'string') return data.trim() === ''
  if (typeof data === 'object') return Object.keys(data as object).length === 0
  return false
}

export function toFailure(error: unknown): ApiFailure {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status
    const detail = (error.response?.data as { detail?: string } | undefined)?.detail
    const isTimeout = error.code === 'ECONNABORTED' || /timeout/i.test(error.message)
    if (isTimeout && !error.response) {
      return {
        message: '请求超时，请稍后重试',
        status,
        offline: false,
      }
    }
    // 后端自己的 5xx 一定带 `detail`（FastAPI 的错误结构）；代理转发失败时只有一个
    // 空响应体。前者是业务错误，后者说明后端进程根本没在跑（此时应该切演示数据并重连）。
    const gatewayDown =
      typeof status === 'number' &&
      status >= 500 &&
      typeof detail !== 'string' &&
      (GATEWAY_ERROR_STATUS.has(status) || isBlankBody(error.response?.data))
    const unreachable = !error.response || gatewayDown
    if (unreachable) connectivity.markOffline(error)
    return {
      message: detail ?? (unreachable ? '后端服务不可达，已切换到离线演示数据' : error.message),
      status,
      offline: unreachable,
    }
  }
  return { message: error instanceof Error ? error.message : String(error), offline: false }
}

/** 统一请求封装：失败时抛出带有 message / status 的 ApiFailure。 */
export async function request<T>(config: Parameters<AxiosInstance['request']>[0]): Promise<T> {
  try {
    const response = await http.request<T>(config)
    return response.data
  } catch (error) {
    throw toFailure(error)
  }
}

export function isOffline(): boolean {
  return connectivity.offline
}

/** 主动探活：成功即自动把全局状态切回在线。 */
export async function probeBackend(timeoutMs = 4000): Promise<boolean> {
  try {
    await http.get('/system/info', { timeout: timeoutMs })
    return true
  } catch {
    return false
  }
}
