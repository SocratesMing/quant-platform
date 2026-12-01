/** 图表配色：跟随明暗主题，供 ECharts 组件在计算 option 时使用。 */

export interface ChartPalette {
  text: string
  muted: string
  axis: string
  grid: string
  tooltipBg: string
  tooltipBorder: string
  up: string
  down: string
  upFill: string
  downFill: string
  ma: [string, string, string, string]
  accent: string
  accentFill: string
  benchmark: string
  drawdown: string
  drawdownFill: string
}

const DARK: ChartPalette = {
  text: '#e7ecf5',
  muted: '#8290a8',
  axis: '#2a3448',
  grid: 'rgba(42, 52, 72, 0.55)',
  tooltipBg: 'rgba(20, 25, 36, 0.96)',
  tooltipBorder: '#313e56',
  up: '#f23645',
  down: '#08b38c',
  upFill: 'rgba(242, 54, 69, 0.22)',
  downFill: 'rgba(8, 179, 140, 0.22)',
  ma: ['#60a5fa', '#f59e0b', '#c084fc', '#22d3ee'],
  accent: '#3b82f6',
  accentFill: 'rgba(59, 130, 246, 0.16)',
  benchmark: '#7d8aa3',
  drawdown: '#f23645',
  drawdownFill: 'rgba(242, 54, 69, 0.16)',
}

const LIGHT: ChartPalette = {
  text: '#0f172a',
  muted: '#64748b',
  axis: '#cbd5e1',
  grid: 'rgba(15, 23, 42, 0.08)',
  tooltipBg: 'rgba(255, 255, 255, 0.98)',
  tooltipBorder: '#dce3ef',
  up: '#d92d20',
  down: '#058060',
  upFill: 'rgba(217, 45, 32, 0.18)',
  downFill: 'rgba(5, 128, 96, 0.18)',
  ma: ['#1d4ed8', '#d97706', '#7c3aed', '#0891b2'],
  accent: '#1d4ed8',
  accentFill: 'rgba(29, 78, 216, 0.12)',
  benchmark: '#64748b',
  drawdown: '#d92d20',
  drawdownFill: 'rgba(217, 45, 32, 0.12)',
}

export function chartPalette(isDark: boolean): ChartPalette {
  return isDark ? DARK : LIGHT
}
