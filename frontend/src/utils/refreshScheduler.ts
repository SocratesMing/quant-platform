type RefreshTask = () => Promise<unknown>

interface RefreshJob {
  key: string
  task: RefreshTask
  intervalMs: number
  nextAt: number
  timer: number | null
  running: boolean
}

export interface RefreshOptions {
  intervalMs: number
  initialDelayMs?: number
}

const jobs = new Map<string, RefreshJob>()
let listening = false

function jittered(intervalMs: number): number {
  const jitter = Math.min(3000, intervalMs * 0.08)
  return intervalMs + Math.random() * jitter
}

function clearJobTimer(job: RefreshJob) {
  if (job.timer !== null) {
    window.clearTimeout(job.timer)
    job.timer = null
  }
}

function schedule(job: RefreshJob, delay = Math.max(0, job.nextAt - Date.now())) {
  clearJobTimer(job)
  if (jobs.get(job.key) !== job || document.hidden || !navigator.onLine) return
  job.timer = window.setTimeout(() => void execute(job), delay)
}

async function execute(job: RefreshJob) {
  job.timer = null
  if (jobs.get(job.key) !== job || document.hidden || !navigator.onLine || job.running) return
  job.running = true
  try {
    await job.task()
  } catch (error) {
    console.warn(`[refresh:${job.key}]`, error)
  } finally {
    job.running = false
    job.nextAt = Date.now() + jittered(job.intervalMs)
    schedule(job)
  }
}

function resumeDueJobs() {
  if (document.hidden || !navigator.onLine) return
  const now = Date.now()
  let index = 0
  for (const job of jobs.values()) {
    clearJobTimer(job)
    const wait = Math.max(0, job.nextAt - now) + index * 120
    job.timer = window.setTimeout(() => void execute(job), wait)
    index += 1
  }
}

function handleVisibility() {
  if (document.hidden) {
    jobs.forEach(clearJobTimer)
  } else {
    resumeDueJobs()
  }
}

function handleOnline() {
  resumeDueJobs()
}

function attachListeners() {
  if (listening || typeof window === 'undefined') return
  listening = true
  document.addEventListener('visibilitychange', handleVisibility)
  window.addEventListener('online', handleOnline)
}

function detachListeners() {
  if (!listening) return
  listening = false
  document.removeEventListener('visibilitychange', handleVisibility)
  window.removeEventListener('online', handleOnline)
}

/**
 * 同一个 key 在全站只保留一个定时任务和一次在途请求。
 * 页面组件只负责注册/注销，隐藏页、断网和请求重叠由调度器统一处理。
 */
export function registerRefresh(
  key: string,
  task: RefreshTask,
  { intervalMs, initialDelayMs }: RefreshOptions,
) {
  if (intervalMs <= 0 || typeof window === 'undefined') return () => undefined
  attachListeners()
  const job: RefreshJob = {
    key,
    task,
    intervalMs,
    nextAt: Date.now() + Math.max(initialDelayMs ?? 0, jittered(intervalMs)),
    timer: null,
    running: false,
  }
  jobs.set(key, job)
  schedule(job)

  return () => {
    if (jobs.get(key) !== job) return
    clearJobTimer(job)
    jobs.delete(key)
    if (!jobs.size) detachListeners()
  }
}

/** 手动刷新后推迟下一次定时刷新，避免刚点完按钮又立即请求。 */
export function markRefreshed(key: string) {
  const job = jobs.get(key)
  if (!job) return
  job.nextAt = Date.now() + jittered(job.intervalMs)
  schedule(job)
}

export function refreshNow(key: string) {
  const job = jobs.get(key)
  if (job) void execute(job)
}
