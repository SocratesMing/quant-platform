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
  text: '#d1d4dc',
  muted: '#9aa0ad',
  axis: '#3b414e',
  grid: 'rgba(59,65,78,0.72)',
  tooltipBg: 'rgba(37,42,55,0.98)',
  tooltipBorder: '#3b414e',
  up: '#f23645',
  down: '#089981',
  upFill: 'rgba(242,54,69,0.24)',
  downFill: 'rgba(8,153,129,0.24)',
  ma: ['#8fb1ff', '#4dd0e1', '#f2a900', '#c8ceda'],
  accent: '#2962ff',
  accentFill: 'rgba(41,98,255,0.18)',
  benchmark: '#8c8f9a',
  drawdown: '#f23645',
  drawdownFill: 'rgba(242,54,69,0.16)',
}

const LIGHT: ChartPalette = {
  text: '#131722',
  muted: '#6a6d78',
  axis: '#c8ceda',
  grid: 'rgba(69,73,85,0.12)',
  tooltipBg: 'rgba(255,255,255,0.98)',
  tooltipBorder: '#dfe3eb',
  up: '#d32f2f',
  down: '#007a63',
  upFill: 'rgba(211,47,47,0.2)',
  downFill: 'rgba(0,122,99,0.2)',
  ma: ['#2458d8', '#00758f', '#a86500', '#6a6d78'],
  accent: '#2962ff',
  accentFill: 'rgba(41,98,255,0.12)',
  benchmark: '#8b8f9a',
  drawdown: '#d32f2f',
  drawdownFill: 'rgba(211,47,47,0.12)',
}

export function chartPalette(isDark: boolean): ChartPalette {
  return isDark ? DARK : LIGHT
}
