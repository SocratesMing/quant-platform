import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'dashboard',
    component: () => import('@/views/DashboardView.vue'),
    meta: { title: '总览' },
  },
  {
    path: '/markets',
    name: 'markets',
    component: () => import('@/views/MarketCenterView.vue'),
    meta: { title: '行情中心' },
  },
  {
    path: '/ashare',
    // A 股全景已并入「行情中心」的 A 股页签，这里只保留旧链接的兼容跳转
    redirect: { path: '/markets', query: { market: 'a_share' } },
  },
  {
    path: '/watchlist',
    name: 'watchlist',
    component: () => import('@/views/WatchlistView.vue'),
    meta: { title: '自选' },
  },
  // 行情中心各卡片的下钻详情页
  {
    path: '/detail/index/:code',
    name: 'index-detail',
    component: () => import('@/views/IndexDetailView.vue'),
    meta: { title: '指数详情' },
  },
  {
    path: '/detail/sector',
    name: 'sector-detail',
    component: () => import('@/views/SectorDetailView.vue'),
    meta: { title: '板块详情' },
  },
  {
    path: '/detail/stock/:symbol',
    name: 'stock-detail',
    component: () => import('@/views/StockDetailView.vue'),
    meta: { title: '品种详情' },
  },
  {
    path: '/detail/breadth',
    name: 'breadth-detail',
    component: () => import('@/views/BreadthDetailView.vue'),
    meta: { title: '涨跌分布详情' },
  },
  {
    path: '/detail/fund-flow',
    name: 'fund-flow-detail',
    component: () => import('@/views/FundFlowDetailView.vue'),
    meta: { title: '资金流详情' },
  },
  {
    path: '/detail/bond/:tenor(\\d+)',
    name: 'bond-detail',
    component: () => import('@/views/BondDetailView.vue'),
    meta: { title: '国债收益率 K线' },
  },
  {
    path: '/strategies',
    name: 'strategies',
    component: () => import('@/views/StrategyManageView.vue'),
    meta: { title: '策略管理' },
  },
  {
    path: '/factors',
    name: 'factors',
    component: () => import('@/views/FactorView.vue'),
    meta: { title: '因子研究' },
  },
  {
    path: '/qa',
    name: 'qa',
    component: () => import('@/views/AgentView.vue'),
    meta: { title: 'AI 问答' },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('@/views/SettingsView.vue'),
    meta: { title: '设置' },
  },
  {
    path: '/strategies/new',
    name: 'strategy-new',
    component: () => import('@/views/StrategyManageView.vue'),
    meta: { title: '新建策略', create: true },
  },
  {
    path: '/strategies/:id/panel',
    name: 'strategy-panel',
    component: () => import('@/views/StrategyPanelView.vue'),
    props: (route) => ({ id: Number(route.params.id) }),
    meta: { title: '策略面板' },
  },
  {
    path: '/backtests',
    name: 'backtests',
    component: () => import('@/views/BacktestView.vue'),
    meta: { title: '回测中心' },
  },
  {
    path: '/runtime',
    name: 'runtime',
    component: () => import('@/views/StrategyRuntimeView.vue'),
    meta: { title: '策略运行中心' },
  },
  {
    path: '/runtime/simulations/:id(\\d+)',
    name: 'simulation-detail',
    component: () => import('@/views/SimulationDetailView.vue'),
    props: (route) => ({ id: Number(route.params.id) }),
    meta: { title: '仿真策略详情' },
  },
  {
    path: '/runtime/simulations/:id(\\d+)/signals',
    name: 'simulation-signals',
    component: () => import('@/views/SimulationDetailView.vue'),
    props: (route) => ({ id: Number(route.params.id) }),
    meta: { title: '仿真策略信号' },
  },
  {
    path: '/backtests/:id(\\d+)',
    name: 'backtest-report',
    component: () => import('@/views/BacktestReportView.vue'),
    props: (route) => ({ id: Number(route.params.id) }),
    meta: { title: '回测报告' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.afterEach((to) => {
  document.title = `${String(to.meta.title ?? '量化研究平台')} · Quant Research Platform`
})

export default router
