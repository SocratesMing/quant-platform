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
