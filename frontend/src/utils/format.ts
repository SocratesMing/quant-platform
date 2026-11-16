/** 详情页通用格式化工具：与各行情组件保持同一套展示口径。 */

export function fmt(value: number | null | undefined, digits = 2): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '--'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

export function pct(value: number | null | undefined, digits = 2): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '--'
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}%`
}

export function money(value: number | null | undefined): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '--'
  if (Math.abs(value) >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (Math.abs(value) >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

export function compact(value: number | null | undefined, digits = 2): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '--'
  if (Math.abs(value) >= 1e8) return `${(value / 1e8).toFixed(digits)} 亿`
  if (Math.abs(value) >= 1e4) return `${(value / 1e4).toFixed(digits)} 万`
  return value.toFixed(0)
}

export function tone(value: number | null | undefined): 'up' | 'down' | 'default' {
  const num = value ?? 0
  if (num > 0) return 'up'
  if (num < 0) return 'down'
  return 'default'
}

/**
 * ISO 时间串 -> 可读时间：`2026-10-08T20:16:54` -> `2026-10-08 20:16:54`。
 *
 * 后端的 `as_of` / `created_at` / `updated_at` 都是本机时区的 ISO 串，
 * 直接渲染会把中间那个 `T` 一起显示出来，所以统一走这里。
 *
 * 纯字符串处理，**不经过 `Date`**：`2026-10-08` 这种只有日期的串若交给
 * `new Date()` 会按 UTC 解析，在负时区里会整体退一天。
 * 顺带兼容带微秒（`…:43.653547`）、带时区后缀（`…Z` / `…+08:00`）
 * 以及已经是 `2026-10-08 20:16:54` 的入参（可重复调用）。
 *
 * 空值返回空串，由调用方按语境决定兜底文案（`|| '--'`、`|| '尚未同步'`）。
 */
export function dateTime(value: string | number | null | undefined, withSeconds = true): string {
  const text = String(value ?? '').trim()
  if (!text) return ''
  const [date, ...rest] = text.split(/[T\s]+/)
  const clock = (rest.join(' ') || '')
    .replace(/\.\d+/, '')
    .replace(/(?:Z|[+-]\d{2}:?\d{2})$/, '')
  if (!clock) return date
  return `${date} ${clock.slice(0, withSeconds ? 8 : 5)}`
}

/** 只精确到分钟：`2026-10-08 20:16`。 */
export function dateTimeShort(value: string | number | null | undefined): string {
  return dateTime(value, false)
}

/** 带时区的抓取时间统一转换到客户端展示时区。 */
export function dateTimeInZone(
  value: string | number | null | undefined,
  timeZone = 'Asia/Shanghai',
): string {
  const text = String(value ?? '').trim()
  if (!text) return ''
  const parsed = new Date(text.replace(' ', 'T'))
  if (Number.isNaN(parsed.getTime())) return dateTime(value)
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
    .format(parsed)
    .replace(/\//g, '-')
}

/** 只保留日期部分：`2026-10-08`。 */
export function dateOnly(value: string | number | null | undefined): string {
  return dateTime(value).split(' ')[0] ?? ''
}

/**
 * K 线 / 成交时间：日线数据的时间部分固定是 `T00:00`，那段是噪音，只留日期；
 * 分钟线（`…T09:35`）则保留到分钟。例：
 * `2026-04-10T00:00` -> `2026-04-10`，`2026-04-10T09:35` -> `2026-04-10 09:35`。
 */
export function barTime(value: string | number | null | undefined): string {
  const text = dateTime(value, false)
  if (!text) return ''
  const [date, clock] = text.split(' ')
  return !clock || clock === '00:00' ? date : text
}

/**
 * 纯数字时钟串 -> `HH:MM:SS`：`092500` -> `09:25:00`。
 *
 * 涨停股池的「首次封板时间」上游就是这种 6 位数字串，直接渲染会是一坨
 * 认不出含义的数字；不是 6 位数字时按普通时间串处理。
 */
export function clockText(value: string | number | null | undefined): string {
  const text = String(value ?? '').trim()
  if (!text) return ''
  if (/^\d{6}$/.test(text)) {
    return `${text.slice(0, 2)}:${text.slice(2, 4)}:${text.slice(4, 6)}`
  }
  return dateTime(text)
}

export function clock(): string {
  return new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

/**
 * 区块级失败清单（`errors` 字段 -> 可渲染的 [key, message] 列表）。
 *
 * `offline` 是离线演示数据自带的一条说明，不是「某个区块取数失败」；
 * 顶部的「后端不可达 · 已切换本地演示数据」横幅已经讲清楚了，
 * 这里把它过滤掉，避免同一件事在页面上说两遍。
 */
/** `errors` 的 key 是后端内部字段名，展示前统一换成中文区块名。 */
const BLOCK_LABELS: Record<string, string> = {
  board: '板块定位',
  members: '板块成分股',
  constituents: '成分股',
  weight: '成分股权重',
  fund_flow: '板块资金流',
  sentiment: '市场情绪',
  breadth: '涨跌分布',
  limit_up: '涨停股池',
  limit_down: '跌停股池',
  activity: '市场活跃度',
  index: '指数行情',
  quote: '实时行情',
  bars: 'K 线历史',
  profile: '公司简况',
  financial: '财务信息',
}

export function blockLabel(key: string): string {
  return BLOCK_LABELS[key] ?? key
}

export function blockIssues(
  errors: Record<string, string> | undefined | null,
): [string, string][] {
  return Object.entries(errors ?? {})
    .filter(([key]) => key !== 'offline')
    .map(([key, message]) => [blockLabel(key), message] as [string, string])
}

/** 是否处于离线演示数据（响应里的 `errors.offline`）。 */
export function isOfflinePayload(errors: Record<string, string> | undefined | null): boolean {
  return typeof errors?.offline === 'string'
}
