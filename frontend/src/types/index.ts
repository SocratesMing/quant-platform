export type MarketKey = 'a_share' | 'futures' | 'metals' | 'forex' | 'us_stock' | 'hk_stock'

export type Period = '1m' | '5m' | '15m' | '30m' | '60m' | '1d' | '1w' | '1M'

export type StrategyStatus = 'draft' | 'running' | 'stopped' | 'archived' | 'error'

export interface MarketInfo {
  key: MarketKey
  name: string
  currency: string
  timezone: string
  periods: Period[]
  default_symbols: string[]
  source: string
  description: string
  supports_orderbook: boolean
  trading_hours: string
}

export interface SymbolInfo {
  symbol: string
  name: string
  market: MarketKey
  exchange: string
  currency: string
  industry: string
  extra: Record<string, unknown>
}

export interface FuturesCatalogProduct {
  product_code: string
  product_name: string
  category: string
  contracts: SymbolInfo[]
}

export interface FuturesCatalogCategory {
  category: string
  products: FuturesCatalogProduct[]
}

export interface FuturesExchangeCatalog {
  exchange: string
  exchange_name: string
  product_count: number
  contract_count: number
  categories: FuturesCatalogCategory[]
}

export interface FuturesCatalog {
  generated_at: string
  total_products: number
  total_contracts: number
  exchanges: FuturesExchangeCatalog[]
}

export interface KlineBar {
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  amount: number
  open_interest: number
}

export interface KlineResponse {
  market: MarketKey
  symbol: string
  name: string
  period: Period
  adjust: string
  source: string
  revision?: number
  data_as_of?: string
  fetched_at?: string
  freshness?: string
  bars: KlineBar[]
}

export interface QuoteSnapshot {
  market: MarketKey
  symbol: string
  name: string
  price: number
  prev_close: number
  open: number
  high: number
  low: number
  change: number
  change_pct: number
  volume: number
  amount: number
  bid: number
  ask: number
  amplitude: number
  turnover_rate: number
  currency: string
  status: string
  timestamp: string
  data_as_of?: string
  fetched_at?: string
  freshness?: string
  source: string
  extra: Record<string, unknown>
}

export interface OrderBookLevel {
  level: number
  price: number
  volume: number
}

export interface OrderBookResponse {
  market: MarketKey
  symbol: string
  bids: OrderBookLevel[]
  asks: OrderBookLevel[]
  bids_volume: number
  asks_volume: number
  spread: number
  timestamp: string
  data_as_of?: string
  fetched_at?: string
  freshness?: string
  source: string
}

export interface BondYieldPoint {
  tenor_years: number
  label: string
  yield_pct: number | null
  previous_yield_pct: number | null
  change_bps: number | null
}

export interface BondYieldCurve {
  region: 'cn' | 'us'
  name: string
  currency: string
  as_of: string
  previous_as_of: string
  source: string
  status: 'ready' | 'unavailable'
  points: BondYieldPoint[]
  spread_2s10s_bps: number | null
  error: string
}

export interface BondYieldOverview {
  generated_at: string
  tenors: number[]
  curves: BondYieldCurve[]
  warnings: string[]
}

export interface BondYieldHistory {
  region: 'cn' | 'us'
  region_name: string
  name: string
  tenor_years: number
  period: '1d'
  source: string
  as_of: string
  bars: KlineBar[]
}

export interface ParamSpec {
  name: string
  label: string
  type: 'int' | 'float' | 'bool' | 'str' | 'enum'
  default: unknown
  min?: number | null
  max?: number | null
  step?: number | null
  choices: unknown[]
  description: string
}

export interface StrategyDiagnostic {
  line: number
  column: number
  end_line?: number | null
  end_column?: number | null
  severity: 'error' | 'warning' | 'info'
  source: string
  code: string
  message: string
}

export interface StrategyAnalyzeResponse {
  ok: boolean
  diagnostics: StrategyDiagnostic[]
  param_specs: ParamSpec[]
  definitions: string[]
}

export interface StrategyVersionRead {
  id: number
  version_no: number
  code: string
  params: Record<string, unknown>
  note: string
  created_at: string
}

export interface StrategyRead {
  id: number
  name: string
  description: string
  market: MarketKey
  symbol: string
  period: Period
  status: StrategyStatus
  tags: string[]
  params: Record<string, unknown>
  latest_version: number
  archived: boolean
  created_at: string
  updated_at: string
}

export interface StrategyDetail extends StrategyRead {
  code: string
  param_specs: ParamSpec[]
  versions: StrategyVersionRead[]
  run_count: number
  last_run_at: string | null
}

/** 策略工作目录里的一个文件 / 子目录。 */
export interface StrategyFileEntry {
  path: string
  name: string
  kind: 'file' | 'dir'
  parent: string
  size: number
  updated_at: string | null
  language: string
  editable: boolean
}

export interface EditorOption {
  key: string
  label: string
  available: boolean
  command: string
}

/** 策略工作目录视图（策略面板左侧目录树）。 */
export interface StrategyWorkspace {
  strategy_id: number
  name: string
  root: string
  relative_root: string
  directory: string
  exists: boolean
  entries: StrategyFileEntry[]
  editors: EditorOption[]
  default_editor: string
  editable_files: string[]
  updated_at: string | null
}

export interface StrategyFileContent {
  path: string
  content: string
  language: string
  editable: boolean
  truncated: boolean
  size: number
  updated_at: string | null
}

export interface WorkspaceOpenResult {
  ok: boolean
  editor: string
  label: string
  path: string
  command: string
  message: string
}

export interface StrategyTemplate {
  key: string
  name: string
  description: string
  market: MarketKey
  symbol: string
  period: Period
  tags: string[]
  code: string
}

export interface DebugSignal {
  time: string
  signal: number
  price: number
  reason: string
}

export interface DebugResult {
  ok: boolean
  message: string
  errors: string[]
  metrics: Record<string, number>
  signals: DebugSignal[]
  tail_equity: Array<{ time: string; equity: number; benchmark: number; position: number }>
  param_specs: ParamSpec[]
  saved_version: number | null
  elapsed_ms: number
}

export interface BacktestMetrics {
  initial_capital: number
  final_equity: number
  total_return: number
  annual_return: number
  benchmark_return: number
  excess_return: number
  annual_volatility: number
  sharpe_ratio: number
  sortino_ratio: number
  calmar_ratio: number
  max_drawdown: number
  max_drawdown_duration: number
  win_rate: number
  profit_factor: number
  trade_count: number
  avg_win: number
  avg_loss: number
  avg_holding_bars: number
  turnover: number
  total_commission: number
}

export interface EquityPoint {
  time: string
  equity: number
  benchmark: number
  drawdown: number
  position: number
}

export interface TradeRecord {
  symbol?: string
  name?: string
  sector?: string
  open_time: string
  close_time: string
  direction: string
  open_price: number
  close_price: number
  size: number
  pnl: number
  return_pct: number
  commission: number
  holding_bars: number
  exit_reason: string
}

export interface BacktestRequest {
  strategy_id?: number | null
  name?: string
  code?: string | null
  params?: Record<string, unknown>
  market?: MarketKey
  symbol?: string
  symbols?: string[]
  period?: Period
  start?: string | null
  end?: string | null
  bars?: number
  initial_capital?: number
  commission_rate?: number
  min_commission?: number
  slippage_bps?: number
  stamp_duty?: number
  position_pct?: number
  allow_short?: boolean
  contract_multiplier?: number | null
  margin_rate?: number | null
  lot_size?: number | null
  tick_size?: number | null
  t_plus_one?: boolean | null
  price_limit_pct?: number | null
  commission_per_lot?: number
  close_today_commission_rate?: number
  enforce_price_limit?: boolean
  engine?: 'portfolio' | 'domestic' | 'fast' | 'nautilus'
}

export interface BacktestJob {
  job_id: string
  priority: number
  status: 'queued' | 'running' | 'success' | 'failed' | 'cancelled'
  worker_id: string
  attempts: number
  heartbeat_at: string
  lease_expires_at: string
  run_id: number | null
  error: string
  payload: BacktestRequest
  created_at: string
  started_at: string
  finished_at: string
}

export interface BacktestResult {
  run_id: number | null
  name: string
  strategy_id: number | null
  factor_id: number | null
  strategy_version_no: number | null
  symbols: string[]
  status: 'pending' | 'running' | 'success' | 'failed'
  engine: string
  market: MarketKey
  symbol: string
  period: Period
  params: Record<string, unknown>
  metrics: BacktestMetrics
  equity_curve: EquityPoint[]
  trades: TradeRecord[]
  logs: string[]
  error: string | null
  duration_ms: number
  created_at: string | null
}

export interface BacktestRunSummary {
  run_id: number
  name: string
  strategy_id: number | null
  factor_id: number | null
  strategy_version_no: number | null
  engine: string
  market: MarketKey
  symbol: string
  period: Period
  status: string
  total_return: number
  sharpe_ratio: number
  max_drawdown: number
  trade_count: number
  duration_ms: number
  created_at: string | null
  live_status?: 'live' | 'published' | 'none' | string
}

// ---------------------------------------------------------------- 策略运行中心
export type SimulationStatus = 'running' | 'stopped' | 'error' | 'superseded'

export interface SimulationExecutionConfig {
  symbols: string[]
  auction_source: 'fuyao'
  external_scheduler: boolean
  /** 行情拉取与策略重跑间隔（秒），默认 1800 秒。 */
  poll_interval_seconds: number
  /** 自动损益刷新与权益快照间隔，默认 1800 秒。 */
  snapshot_interval_seconds: number
  history_bars: number
  position_pct: number
  allow_short: boolean
  /** 是否生成早盘、日盘收盘及适用夜盘信号。 */
  signal_push_enabled?: boolean
  /** 账户级早盘信号时间（HH:MM）；留空使用全局配置。 */
  signal_push_morning?: string
  /** 账户级收盘信号时间（HH:MM）；留空使用全局配置。 */
  signal_push_close?: string
  /** 账户级夜盘信号时间（HH:MM）；留空按期货品种自动识别。 */
  signal_push_night?: string
  /** 收盘目标未变化时仍强制推送。 */
  signal_push_close_always?: boolean
  /** 夜盘目标未变化时仍强制推送。 */
  signal_push_night_always?: boolean
  commission_rate: number | null
  min_commission: number | null
  slippage_bps: number
  stamp_duty: number
  contract_multiplier: number | null
  margin_rate: number | null
  lot_size: number | null
  tick_size: number | null
  commission_per_lot: number
  close_today_commission_rate: number
}

export interface SimulationAccount {
  id: number
  name: string
  strategy_id: number | null
  backtest_run_id: number | null
  mode: 'simulation'
  status: SimulationStatus
  auto_start: boolean
  strategy_version_no: number
  market: MarketKey
  symbol: string
  period: Period
  params: Record<string, unknown>
  execution: Partial<SimulationExecutionConfig>
  notional_capital: number
  cash: number
  equity: number
  position_value: number
  margin_used: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  total_return: number
  total_fees: number
  last_targets: Record<string, number>
  last_market_time: string
  last_signal_time: string
  last_run_at: string | null
  next_run_at: string | null
  last_error: string
  published_at: string | null
  updated_at: string | null
  position_count: number
  order_count: number
  signal_count: number
}

export interface SimulationPublishRequest {
  account_name?: string
  notional_capital: number
  params?: Record<string, unknown>
  execution: Partial<SimulationExecutionConfig>
  auto_start?: boolean
}

export interface SimulationPublishResponse {
  account: SimulationAccount
  superseded_id: number | null
  warning: string
}

export interface SimulationPosition {
  id: number
  symbol: string
  name: string
  quantity: number
  available_quantity: number
  avg_price: number
  last_price: number
  market_value: number
  realized_pnl: number
  unrealized_pnl: number
  return_pct: number
  trade_date: string
  opened_at: string | null
  updated_at: string | null
}

export interface SimulationOrder {
  id: number
  order_ref: string
  symbol: string
  name: string
  side: 'buy' | 'sell'
  quantity: number
  order_type: string
  status: 'filled' | 'rejected' | 'submitted' | 'cancelled'
  target_weight: number
  requested_price: number
  fill_price: number
  notional: number
  fee: number
  realized_pnl: number
  signal_time: string
  reason: string
  error: string
  created_at: string
  filled_at: string | null
}

export interface SimulationSignalDetail {
  symbol: string
  name?: string
  action?: string
  quantity?: number
  avg_price?: number
  price?: number
  multiplier?: number
  pnl?: number | null
  pnl_pct?: number | null
  opened_at?: string
  holding_days?: number | null
  holding_text?: string
  source?: 'estimate' | 'realized' | string
}

export interface SimulationSignal {
  id: number
  simulation_id: number
  signal_time: string
  market_time: string
  source: string
  targets: Record<string, number>
  prices: Record<string, number>
  details?: Record<string, SimulationSignalDetail>
  slot?: 'bar' | 'morning' | 'close' | 'night'
  action?: string
  action_cn?: string
  changed: boolean
  order_count: number
  created_at: string
}

export interface SimulationSignalPushResult {
  account_id: number
  slot: string
  action: string
  action_cn: string
  message: string
  saved_path: string
  dispatched: boolean
  reason: string
  channels: Array<{
    channel: string
    enabled: boolean
    sent: boolean
    error?: string
  }>
}

export interface SimulationSignalPushUpdate {
  enabled: boolean
  close_always?: boolean
  night_always?: boolean
  morning_time?: string
  close_time?: string
  night_time?: string
}

export interface SimulationEquityPoint {
  time: string
  cash: number
  equity: number
  position_value: number
  margin_used: number
  realized_pnl: number
  unrealized_pnl: number
  total_fees: number
  exposure: number
}

export interface SimulationPnlAnalysis {
  account_id: number
  interval: 'daily' | 'hourly'
  start: string
  end: string
  points: SimulationEquityPoint[]
  total_return: number
  max_drawdown: number
  realized_pnl: number
  unrealized_pnl: number
  total_fees: number
  current_exposure: number
  gross_exposure: number
  net_exposure: number
  winning_positions: number
  losing_positions: number
}

export interface SimulationLog {
  id: number
  level: string
  message: string
  created_at: string
}

export interface SimulationChartSymbol {
  symbol: string
  name: string
  position_quantity: number
  avg_price: number
  last_price: number
  unrealized_pnl: number
  order_count: number
  target_weight: number
}

export interface SimulationTradeMarker {
  order_id: number
  order_ref: string
  symbol: string
  side: 'buy' | 'sell'
  time: string
  signal_time: string
  price: number
  quantity: number
  unit: string
  notional: number
  fee: number
  realized_pnl: number
  reason: string
}

export interface SimulationKlineResponse {
  account_id: number
  market: MarketKey
  symbol: string
  name: string
  period: Period
  adjust: string
  source: string
  bars: KlineBar[]
  markers: SimulationTradeMarker[]
  symbols: SimulationChartSymbol[]
}

export interface SimulationSummary {
  total: number
  running: number
  stopped: number
  error: number
  total_notional: number
  total_equity: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  position_count: number
  order_count: number
  signal_count: number
  last_run_at: string | null
}

export interface LiveTradingStatus {
  available: boolean
  status: string
  reason: string
}

// ---------------------------------------------------------------- 因子研究
export type FactorMethod = 'threshold' | 'zscore' | 'percentile'

export interface FactorDefinition {
  id: number
  name: string
  description: string
  expression: string
  method: FactorMethod
  market: MarketKey
  symbol: string
  period: Period
  adjust: 'none' | 'qfq' | 'hfq'
  window: number
  long_threshold: number
  short_threshold: number
  allow_short: boolean
  bars: number
  tags: string[]
  created_at: string
  updated_at: string
}

export type FactorDefinitionPayload = Omit<
  FactorDefinition,
  'id' | 'created_at' | 'updated_at'
>

export interface FactorPreviewPoint {
  time: string
  close: number
  raw: number | null
  value: number | null
  signal: number
}

export interface FactorStats {
  valid_points: number
  coverage: number
  mean: number
  std: number
  min: number
  max: number
  last: number | null
  long_bars: number
  short_bars: number
  flat_bars: number
  switch_count: number
}

export interface FactorPreview {
  factor_id: number
  name: string
  expression: string
  method: FactorMethod
  market: MarketKey
  symbol: string
  symbol_name: string
  period: Period
  adjust: string
  window: number
  long_threshold: number
  short_threshold: number
  allow_short: boolean
  source: string
  bars: number
  start: string
  end: string
  stats: FactorStats
  points: FactorPreviewPoint[]
}

export interface FactorPreviewRequest {
  market?: MarketKey
  symbol?: string
  period?: Period
  adjust?: 'none' | 'qfq' | 'hfq'
  bars?: number
  start?: string | null
  end?: string | null
}

export interface FactorBacktestRequest {
  name?: string
  market?: MarketKey
  symbol?: string
  period?: Period
  start?: string | null
  end?: string | null
  bars?: number
  initial_capital?: number
  commission_rate?: number | null
  min_commission?: number | null
  slippage_bps?: number
  stamp_duty?: number
  position_pct?: number
  allow_short?: boolean
  contract_multiplier?: number | null
  margin_rate?: number | null
  lot_size?: number | null
  tick_size?: number | null
  t_plus_one?: boolean | null
  price_limit_pct?: number | null
  commission_per_lot?: number
  close_today_commission_rate?: number
  enforce_price_limit?: boolean
  engine?: 'domestic' | 'fast' | 'nautilus'
}

/** K 线上的买卖点标注（回测报告 / 仿真运行共用）。 */
export interface KlineMarker {
  /** 与 K 线 `time` 同格式的时间串，例如 `2024-09-27T00:00` */
  time: string
  price: number
  side: 'buy' | 'sell'
  /** 主文案（例如 `买 12.13`） */
  text: string
  /** 副文案（例如成交量 `15,600股` / `1手`） */
  subtext?: string
}

export interface SystemInfo {
  app: string
  version: string
  data_mode: string
  primary_data_source?: string
  primary_data_source_label?: string
  data_source_fallback?: boolean
  adapters: Record<string, string>
  markets: string[]
  engines: Record<string, { available: boolean; description: string }>
  defaults: Record<string, number>
  cache: Record<string, number>
  active_engine: string
}

export interface ExecutorPoolMetrics {
  max_workers: number
  in_flight: number
  completed: number
  timeouts: number
  errors: number
}

export interface SystemDiagnostics {
  version: string
  data_mode: string
  embedded_background_workers: boolean
  executors: Record<'interactive' | 'background', ExecutorPoolMetrics>
  cache: Record<string, number>
  quote_hub: {
    clients: number
    running: boolean
    subscribed_markets: Record<string, number>
    orderbooks: number
    backoff_markets: Record<string, { fails: number }>
  }
  store: Record<string, unknown>
  sync: Record<string, unknown>
  sources: Record<string, Record<string, unknown>>
}

// ---------------------------------------------------------------- 数据管理
export interface StoreSeries {
  market: MarketKey
  symbol: string
  period: Period
  adjust: string
  rows: number
  start: string
  end: string
  source: string
  updated_at: string
  validated_at: string
  size_bytes: number
}

export interface StoreStats {
  enabled: boolean
  root: string
  series: number
  rows: number
  size_bytes: number
  markets: string[]
  adjustments: Record<string, number>
  updated_at: string
}

export interface StoreOverview {
  enabled: boolean
  write_through: boolean
  stats: StoreStats
  series: StoreSeries[]
}

export interface ProviderInfo {
  key: string
  label?: string
  badge?: string
  description?: string
  requires_key?: boolean
  docs_url?: string
  available: boolean
  reason: string
  markets: MarketKey[]
  builtin?: boolean
}

export interface DataSourceMarketRoute {
  market: MarketKey
  name: string
  adapter: string
  selected_source: string
  override_source: string
  effective_source: string
  fallback: boolean
  chains: Record<string, string[]>
  degraded: boolean
  last_error: string
  configured_providers: string[]
  available_providers: string[]
}

export interface ProviderOverview {
  data_mode: string
  primary?: string
  primary_label?: string
  fallback?: boolean
  store_enabled: boolean
  history_start_date?: string
  providers: ProviderInfo[]
  markets: DataSourceMarketRoute[]
}

export interface IngestResultRow {
  market: string
  symbol: string
  period: string
  adjust: string
  ok: boolean
  rows: number
  start: string
  end: string
  source: string
  error: string
}

export interface IngestResponse {
  requested: number
  succeeded: number
  failed: number
  changed_datasets: number
  results: IngestResultRow[]
  stats: StoreStats
}

export interface IngestRequest {
  market?: MarketKey | null
  symbols?: string[]
  period?: Period
  bars?: number
  start?: string | null
  end?: string | null
  adjust?: 'none' | 'qfq' | 'hfq' | null
  all_markets?: boolean
}

// ---------------------------------------------------------------- 设置页
export type SettingsSource = 'stored' | 'env' | 'default'

export interface SettingsField {
  key: string
  label: string
  group: string
  kind: 'str' | 'bool' | 'int' | 'float' | 'enum' | 'date'
  secret: boolean
  value: string | number | boolean | null
  configured: boolean
  source: SettingsSource
  placeholder: string
  description: string
  choices: unknown[]
  default: unknown
  provider: string
  section: string
}

export interface SettingsGroup {
  key: string
  label: string
  description: string
  fields: SettingsField[]
}

export interface SecurityInfo {
  encryption: string
  key_source: string
  key_file: string
  settings_file: string
  updated_at: string
}

export interface LlmStatus {
  configured: boolean
  provider: string
  provider_label: string
  base_url: string
  model: string
}

export interface LlmProviderPreset {
  id: string
  label: string
  description: string
  base_url: string
  models: string[]
  api_key_url: string
  docs_url: string
  badge: string
  requires_api_key: boolean
}

export interface SettingsView {
  groups: SettingsGroup[]
  security: SecurityInfo
  llm: LlmStatus
  llm_providers: LlmProviderPreset[]
  datasource?: ProviderOverview
  stored_fields: string[]
}

export type SettingsTestTarget =
  | 'llm'
  | 'akshare'
  | 'oanda'
  | 'polygon'
  | 'fuyao'
  | 'ib'
  | 'email'
  | 'feishu'
  | 'wecom'

export interface SettingsTestResult {
  target: string
  ok: boolean
  message: string
  elapsed_ms: number
  detail: Record<string, unknown>
}

// ---------------------------------------------------------------- 问答 Agent
export interface AgentStatus {
  enabled: boolean
  configured: boolean
  framework: string
  framework_version: string
  provider: string
  provider_label: string
  model: string
  base_url: string
  auto_backtest: boolean
  auto_save_strategy: boolean
  default_bars: number
  hint: string
}

export interface AgentChatRequest {
  message: string
  thread_id?: string | null
  market?: MarketKey | null
  symbol?: string | null
  period?: Period | null
  bars?: number | null
  name?: string | null
  auto_backtest?: boolean | null
  save_strategy?: boolean | null
}

export interface AgentStreamEvent {
  type:
    | 'stage'
    | 'session'
    | 'tool'
    | 'token'
    | 'code'
    | 'strategy'
    | 'backtest'
    | 'message'
    | 'warning'
    | 'error'
    | 'done'
  stage?: string
  label?: string
  thread_id?: string
  tool?: string
  status?: string
  detail?: string
  text?: string
  code?: string
  language?: string
  validated?: boolean
  message?: string
  param_specs?: ParamSpec[]
  id?: number
  name?: string
  market?: MarketKey
  symbol?: string
  period?: Period
  run_id?: number | null
  engine?: string
  duration_ms?: number
  metrics?: BacktestMetrics
  equity_curve?: EquityPoint[]
  trades?: TradeRecord[]
  logs?: string[]
  error?: string | null
  content?: string
  mode?: string
}

/** 历史会话摘要（问答页左侧列表） */
export interface AgentSessionSummary {
  id: number
  thread_id: string
  title: string
  market: string
  symbol: string
  period: string
  mode: string
  turn_count: number
  preview: string
  created_at: string
  updated_at: string
}

/** 历史会话里的一轮问答（payload 与前端 QaTurn 对齐，字段为下划线命名） */
export interface AgentTurnRecord {
  seq: number
  question: string
  status: string
  payload: Record<string, any>
  created_at: string
}

export interface AgentSessionDetail extends AgentSessionSummary {
  turns: AgentTurnRecord[]
}

// ---------------------------------------------------------------- 自选模块
export interface WatchItem {
  id: number
  market: MarketKey
  symbol: string
  name: string
  note: string
  sort_order: number
  created_at: string
}

export interface WatchGroup {
  market: MarketKey
  label: string
  items: WatchItem[]
}

export interface WatchQuote {
  market: MarketKey
  symbol: string
  name: string
  price: number
  prev_close: number
  change: number
  change_pct: number
  volume: number
  amount: number
  currency: string
  timestamp: string
  source: string
  status: string
}

// ---------------------------------------------------------------- 标的字典
export interface SymbolStats {
  total: number
  markets: Record<string, number>
  file: string
  size_bytes: number
  updated_at: string
  refresh_hours: number
  stale: boolean
  market_status: Record<
    string,
    {
      state: 'success' | 'failed'
      updated_at: string
      last_success_at: string
      source?: string
      error: string
    }
  >
  last_error: string
}

// ---------------------------------------------------------------- 数据同步
export interface SyncStatus {
  running: boolean
  runs: number
  last_reason: string
  last_started: string
  last_finished: string
  last_error: string
  last_result: Record<string, unknown>
  enabled: boolean
  interval_minutes: number
  on_startup: boolean
  markets: string[]
  data_mode: string
  next_run_at: string
  active_job_id: string
}

export type SyncJobStatus = 'queued' | 'running' | 'success' | 'partial' | 'failed' | 'skipped' | 'cancelled'

export interface SyncJob {
  job_id: string
  reason: string
  force: boolean
  status: SyncJobStatus
  stage: string
  total: number
  completed: number
  failed: number
  progress: number
  summary: Record<string, unknown>
  error: string
  duration_ms: number
  created_at: string
  started_at: string
  finished_at: string
  reused?: boolean
}

// ---------------------------------------------------------------- 市场情绪与资金
export interface MarketSentimentItem {
  symbol: string
  name: string
  price: number
  prev_close?: number
  open?: number
  high?: number
  low?: number
  change_pct: number
  amount: number
  volume: number
  /** 行业（A 股涨停股池带） */
  industry?: string
  /** 附加标签，例如涨停统计「2/2」 */
  tag?: string
  market?: MarketKey
}

export interface MarketSentimentSector {
  name: string
  change_pct: number
  main_net: number
  main_pct: number
  inflow: number
  outflow: number
  amount: number
  leader: string
  companies: number
  source?: string
}

export interface MarketSentimentBreadth {
  total: number
  up: number
  down: number
  flat: number
  up_ratio: number
  /** A 股全市场口径无法给出个股平均涨跌幅，此时为 null */
  avg_change_pct: number | null
  limit_up: number
  limit_down: number
  /** 市场活跃度（仅 A 股全市场口径有） */
  activity_ratio: number | null
  real_change_pct: number | null
}

export interface MarketSentimentCapital {
  amount: number
  volume: number
  net_inflow: number | null
  net_inflow_pct: number | null
  net_inflow_source: string
  net_inflow_note: string
  amount_top: MarketSentimentItem[]
}

export interface MarketSentiment {
  market: MarketKey
  name: string
  as_of: string
  source: string
  /** market = 全市场口径，sample = 采样口径，unavailable = 本次无数据 */
  scope: 'market' | 'sample' | 'unavailable'
  scope_note: string
  sample_size: number
  threshold: number
  breadth: MarketSentimentBreadth
  capital: MarketSentimentCapital
  top_gainers: MarketSentimentItem[]
  top_losers: MarketSentimentItem[]
  sectors: MarketSentimentSector[]
  note: string
  errors: Record<string, string>
}

// ---------------------------------------------------------------- A 股市场全景
export interface AshareIndex {
  code: string
  name: string
  price: number
  change: number
  change_pct: number
  amount: number
}

export interface AshareLimitItem {
  symbol: string
  name: string
  price: number
  change_pct: number
  amount: number
  turnover_rate: number
  seal_amount: number
  first_seal_time: string
  last_seal_time: string
  break_count: number
  limit_up_days: string
  industry: string
}

export interface AshareSectorFlow {
  name: string
  change_pct: number
  main_net: number
  main_pct: number
  super_net: number
  leader: string
  /** 数据来源标记（东财 / 同花顺），后端降级时同步返回 */
  source?: string
  inflow?: number
  outflow?: number
  companies?: number
}

export interface AshareSector {
  name: string
  /** 板块代码（新浪 label / 东财 BK 代码），用于跳转板块详情 */
  code?: string
  change_pct: number
  amount: number
  turnover: number
  up_count: number
  down_count: number
  total_count?: number
  leader: string
  leader_symbol?: string
  leader_pct: number
}

export interface AshareFundFlow {
  date?: string
  sh_close?: number
  sh_pct?: number
  sz_close?: number
  sz_pct?: number
  main_net?: number
  main_pct?: number
  super_net?: number
  super_pct?: number
  big_net?: number
  big_pct?: number
  medium_net?: number
  medium_pct?: number
  small_net?: number
  small_pct?: number
  history?: AshareFundFlowPoint[]
  /** 数据来源标记（东财大盘资金 / 同花顺行业汇总） */
  source?: string
  /** 降级说明，例如明细分项暂不可用 */
  note?: string
}

export interface AshareOverview {
  as_of: string
  indices: AshareIndex[]
  limit_up: { count: number; items: AshareLimitItem[] }
  limit_down: { count: number; items: AshareLimitItem[] }
  activity: Record<string, unknown>
  fund_flow: AshareFundFlow
  sectors: {
    flow: AshareSectorFlow[]
    industry: AshareSector[]
    concept: AshareSector[]
  }
  errors: Record<string, string>
}

// ---------------------------------------------------------------- 详情页数据

export interface AshareIndexQuote {
  code: string
  symbol: string
  name: string
  price: number
  change: number
  change_pct: number
  prev_close: number
  open: number
  high: number
  low: number
  volume: number
  amount: number
}

export interface AshareIndexDetail {
  as_of: string
  code: string
  symbol: string
  name: string
  quote: AshareIndexQuote | null
  bars: KlineBar[]
  source: string
  errors: Record<string, string>
}

export interface AshareSectorMember {
  symbol: string
  name: string
  price: number
  change: number
  change_pct: number
  volume: number
  amount: number
  turnover_rate: number
  market_cap: number
}

export interface AshareSectorDetail {
  as_of: string
  code: string
  name: string
  indicator: string
  change_pct: number
  change: number
  amount: number
  leader: string
  leader_symbol: string
  leader_pct: number
  total_count: number
  up_count: number
  down_count: number
  members: AshareSectorMember[]
  source: string
  errors: Record<string, string>
}

export interface AshareBreadth {
  as_of: string
  activity: Record<string, unknown>
  limit_up: { count: number; items: AshareLimitItem[] }
  limit_down: { count: number; items: AshareLimitItem[] }
  errors: Record<string, string>
}

export interface AshareFundFlowPoint {
  date: string
  sh_close: number
  sh_pct: number
  sz_close: number
  sz_pct: number
  main_net: number
  main_pct: number
  super_net: number
  super_pct: number
  big_net: number
  big_pct: number
  medium_net: number
  medium_pct: number
  small_net: number
  small_pct: number
}

export interface AshareFundFlowDetail {
  as_of: string
  latest: AshareFundFlow
  history: AshareFundFlowPoint[]
  errors: Record<string, string>
}

// ------------------------------------------------- 个股详情（公司 / 财务 / 资金）

export interface AshareStockProfile {
  full_name: string
  english_name: string
  former_name: string
  industry: string
  market: string
  legal_person: string
  registered_capital: number
  found_date: string
  list_date: string
  website: string
  email: string
  phone: string
  fax: string
  address: string
  office_address: string
  postcode: string
  main_business: string
  business_scope: string
  intro: string
  indices: string
  a_code: string
  a_name: string
  h_code: string
  h_name: string
  products: string
  product_types: string
}

export interface AshareFinancialPeriod {
  period: string
  report: string
  revenue: number | null
  revenue_yoy: number | null
  net_profit: number | null
  net_profit_yoy: number | null
  deducted_net_profit: number | null
  deducted_net_profit_yoy: number | null
  eps: number | null
  bvps: number | null
  ocf_per_share: number | null
  roe: number | null
  gross_margin: number | null
  net_margin: number | null
  debt_ratio: number | null
  current_ratio: number | null
  quick_ratio: number | null
}

export interface AshareFinancial {
  periods: AshareFinancialPeriod[]
  latest: AshareFinancialPeriod | null
  total_periods: number
  available_fields: string[]
}

export interface AshareMoneyFlowLevel {
  key: string
  label: string
  note: string
  turnover: number
  net: number
  inflow: number
  outflow: number
}

export interface AshareMoneyFlowDay {
  date: string
  close: number
  change_pct: number
  net_amount: number
  net_ratio: number
  main_net: number
  main_inflow: number
  main_outflow: number
  levels: AshareMoneyFlowLevel[]
}

export interface AshareMoneyFlowWindow {
  label: string
  days: number
  start: string
  end: string
  net_amount: number
  main_net: number
  change_pct: number | null
}

export interface AshareStockFundFlow {
  today: AshareMoneyFlowDay
  windows: AshareMoneyFlowWindow[]
  history: AshareMoneyFlowDay[]
  days: number
  main_note: string
  source: string
}

export interface AshareStockDetail {
  as_of: string
  symbol: string
  name: string
  market: string
  profile: AshareStockProfile | null
  financial: AshareFinancial | null
  fund_flow: AshareStockFundFlow | null
  errors: Record<string, string>
}

// ------------------------------------------------------------ 指数成分股

export interface AshareIndexConstituent {
  rank: number
  symbol: string
  name: string
  weight: number | null
  exchange: string
  included_on: string
  price: number
  change: number
  change_pct: number | null
  change_pct_5d: number | null
  change_pct_10d: number | null
  volume: number
  amount: number
}

export interface AshareIndexConstituents {
  as_of: string
  code: string
  name: string
  trade_date: string
  total: number
  has_weight: boolean
  weight_sum: number | null
  up_count: number
  down_count: number
  flat_count: number
  change_cap: number
  members: AshareIndexConstituent[]
  source: string
  errors: Record<string, string>
}

// ---------------------------------------------------------------- 本地信号盒子
export interface LocalSignalMessage {
  id: number
  kind: string
  source: string
  title: string
  body: string
  created_at: string
  read_at: string | null
}

export interface LocalSignalList {
  items: LocalSignalMessage[]
  unread: number
  has_more: boolean
}

export interface LocalUnreadState {
  unread: number
  latest_id: number
}

export interface LocalReadResult {
  updated: number
  unread: number
}
