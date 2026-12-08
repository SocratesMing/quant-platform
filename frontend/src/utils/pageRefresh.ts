export interface PageRefreshResult {
  total: number
  succeeded: number
  failed: number
  errors: string[]
  completedAt: number
}

type PageRefreshHandler = () => Promise<void> | void

const handlers = new Map<symbol, PageRefreshHandler>()

export function registerPageRefresh(handler: PageRefreshHandler): () => void {
  const key = Symbol('page-refresh')
  handlers.set(key, handler)
  return () => {
    handlers.delete(key)
  }
}

export async function refreshRegisteredPage(): Promise<PageRefreshResult> {
  const active = [...handlers.values()]
  const results = await Promise.allSettled(active.map((handler) => handler()))
  const errors = results
    .filter((result): result is PromiseRejectedResult => result.status === 'rejected')
    .map((result) =>
      result.reason instanceof Error ? result.reason.message : String(result.reason),
    )
  return {
    total: results.length,
    succeeded: results.length - errors.length,
    failed: errors.length,
    errors,
    completedAt: Date.now(),
  }
}

export function resetPageRefreshHandlers(): void {
  handlers.clear()
}
