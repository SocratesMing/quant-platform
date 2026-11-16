import type { Period } from '@/types'

const PREFIX = 'qp.workspace.v1'

export type ChartType = 'candle_solid' | 'ohlc' | 'area'

export interface StoredChartPoint {
  dataIndex?: number
  timestamp?: number
  value?: number
}

export interface StoredDrawing {
  name: string
  points: StoredChartPoint[]
}

export interface StoredChartPreferences {
  chartType: ChartType
  drawings: StoredDrawing[]
}

function fullKey(key: string): string {
  return `${PREFIX}.${key}`
}

export function readWorkspace<T>(
  key: string,
  fallback: T,
  validate?: (value: unknown) => value is T,
): T {
  try {
    const raw = localStorage.getItem(fullKey(key))
    if (!raw) return fallback
    const value = JSON.parse(raw) as unknown
    if (validate && !validate(value)) return fallback
    return value as T
  } catch {
    return fallback
  }
}

export function writeWorkspace(key: string, value: unknown): boolean {
  try {
    localStorage.setItem(fullKey(key), JSON.stringify(value))
    return true
  } catch {
    return false
  }
}

export function removeWorkspace(key: string): void {
  try {
    localStorage.removeItem(fullKey(key))
  } catch {
    /* storage can be unavailable in private or restricted contexts */
  }
}

export function readPanelWidth(key: string, fallback: number, min: number, max: number): number {
  const value = readWorkspace<number>(key, fallback, (candidate): candidate is number => (
    typeof candidate === 'number' && Number.isFinite(candidate)
  ))
  return Math.min(max, Math.max(min, value))
}

export function storePanelWidth(key: string, value: number, min: number, max: number): boolean {
  return writeWorkspace(key, Math.min(max, Math.max(min, value)))
}

export function chartPreferencesKey(
  market: string,
  symbol: string,
  period?: Period,
  adjust?: string,
): string {
  return `chart.${market}.${symbol}.${period ?? 'default'}.${adjust ?? 'default'}`
}

export function readChartPreferences(
  key: string,
  fallbackType: ChartType = 'candle_solid',
): StoredChartPreferences {
  return readWorkspace<StoredChartPreferences>(
    key,
    { chartType: fallbackType, drawings: [] },
    (value): value is StoredChartPreferences => {
      if (!value || typeof value !== 'object') return false
      const candidate = value as Partial<StoredChartPreferences>
      return (
        candidate.chartType === 'candle_solid'
        || candidate.chartType === 'ohlc'
        || candidate.chartType === 'area'
      ) && Array.isArray(candidate.drawings)
    },
  )
}

export function writeChartPreferences(key: string, value: StoredChartPreferences): boolean {
  return writeWorkspace(key, value)
}
