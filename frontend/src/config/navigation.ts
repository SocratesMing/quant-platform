export interface NavItem {
  path: string
  label: string
  icon: string
}

export interface NavGroup {
  id: string
  label: string
  items: NavItem[]
}

export const navGroups: NavGroup[] = [
  {
    id: 'workspace',
    label: '工作台',
    items: [
      { path: '/', label: '总览', icon: 'DataBoard' },
      { path: '/markets', label: '行情中心', icon: 'TrendCharts' },
      { path: '/watchlist', label: '自选', icon: 'Star' },
    ],
  },
  {
    id: 'research',
    label: '策略研发',
    items: [
      { path: '/strategies', label: '策略管理', icon: 'Files' },
      { path: '/factors', label: '因子研究', icon: 'DataAnalysis' },
      { path: '/backtests', label: '回测中心', icon: 'Histogram' },
      { path: '/runtime', label: '策略运行', icon: 'Monitor' },
    ],
  },
  {
    id: 'intelligence',
    label: '智能分析',
    items: [{ path: '/qa', label: 'AI 问答', icon: 'MagicStick' }],
  },
]
