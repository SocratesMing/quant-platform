/**
 * 本地信号盒子的纯函数：文案拆标题、多标签页 leader 选举、桌面通知开关判定。
 */

export const LEADER_TTL_MS = 12_000

export interface LeaderState {
  at: number
  tab: string
}

/** 首行 `【标题】日期` 拆成标题与正文；正文保留内部换行与缩进。 */
export function splitSignalMessage(text: string): { title: string; body: string } {
  const raw = String(text ?? '')
  const lines = raw.split(/\r?\n/)
  const first = (lines[0] ?? '').trim()
  const match = first.match(/^【(.+?)】/)
  const title = (match?.[1] ?? first).trim().slice(0, 60)
  const body = lines.slice(1).join('\n').replace(/\s+$/, '')
  return { title, body }
}

/** 只有 leader 标签页弹桌面通知，避免多开页面时重复弹窗。 */
export function electLeader(now: number, stored: LeaderState, tabId: string): boolean {
  if (stored.tab === tabId) return true
  return now - stored.at > LEADER_TTL_MS
}

/** 开关与浏览器权限都满足时才允许弹系统通知。 */
export function canShowDesktopToast(enabled: boolean, permission: string): boolean {
  return Boolean(enabled) && permission === 'granted'
}

/** Ctrl/Cmd + Shift + S：任何页面打开信号盒子。 */
export function isSignalBoxShortcut(event: {
  ctrlKey: boolean
  metaKey: boolean
  shiftKey: boolean
  key: string
}): boolean {
  return Boolean(event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 's'
}

/**
 * 轮询只取第一页；把已加载的更早消息和本地已读标记合并回来，
 * 否则「加载更早」5 秒后就会被下一次轮询冲掉。
 */
export function mergeSignalPages<T extends { id: number; read_at: string | null }>(
  current: T[],
  next: T[],
): T[] {
  if (!next.length) return current
  const byId = new Map(current.map((item) => [item.id, item]))
  const merged = next.map((item) => {
    const older = byId.get(item.id)
    return older?.read_at && !item.read_at ? { ...item, read_at: older.read_at } : item
  })
  const minNext = Math.min(...next.map((item) => item.id))
  return [...merged, ...current.filter((item) => item.id < minNext)]
}
