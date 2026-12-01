# 架构设计

## 总览

```
┌──────────────────────────── Vue 3 SPA ────────────────────────────┐
│  Dashboard  │  行情中心  │  策略面板  │  策略管理  │  回测中心     │
│  Pinia store: market / strategy / backtest / app                  │
│  ECharts(K线·盘口·净值)  Monaco(策略代码)  Element Plus(交互)  │
└───────────────┬───────────────────────────────────────────────────┘
                │ REST /api/v1  +  WebSocket /api/v1/ws/quotes
┌───────────────▼──────────────── FastAPI ──────────────────────────┐
│ api/v1: markets · strategies · backtests · system · ws            │
│ services/market   : 适配器注册表 + TTL 缓存 + 降级策略             │
│ services/strategy : 模板 · 沙箱运行 · 版本管理                     │
│ services/backtest : DomesticEventEngine · FastVector · Nautilus    │
│ db: SQLAlchemy async (SQLite)  strategies / versions / runs        │
└───────────────┬───────────────────────────────────────────────────┘
                │
    akshare(实时) ──────►  ResilientAdapter ──────►  合成行情(兜底/离线)
```

## 模块划分

### 1. 行情中心

- **适配器模式**：`MarketAdapter` 定义 `search / kline / quote / orderbook` 四个方法，新增数据源只需实现该接口。
- **多源链路 + 熔断**：`AkshareAdapter` 为每个市场准备多个上游（东财 → 新浪 → 中行 / 上金所），
  依次尝试、首个成功者胜出，并把真实上游写进 `source`；某上游连续失败 3 次进入 120 秒冷却，
  避免逐请求等待超时。健康状态通过 `/api/v1/system/markets/{market}/status` 暴露。
- **单品种报价不打全市场表**：`quote()` 只读快照缓存，缓存未命中时直接走 K 线，
  避免为一个代码去拉整张全市场行情表（这是首屏 20 秒延迟的根因）。

### 1.1 数据分层：本地库 + 第三方源 + akshare

```
        ┌──────────────┐  缺失/过期  ┌───────────────────────────┐   失败   ┌─────────┐
kline → │ LocalStore   │ ──────────► │ OANDA / Polygon / IB      │ ───────► │ akshare │
        │ (Parquet)    │ ◄────────── │ / IB（按配置启用）        │          └─────────┘
        └──────────────┘  写穿        └───────────────────────────┘
               ▲                                     │ 全链路失败
               │                                     ▼
        回测读本地 → 可复现                      合成行情（auto 模式）
```

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| `LocalDataStore` | `market/store.py` | 按 `market/symbol/period/adjust` 分区的 Parquet 行情库、manifest 清单、按时间去重合并、新鲜度判定 |
| `LocalStoreAdapter` | `market/local_source.py` | 把本地库当作一个数据源（链路优先级最高） |
| `ChainAdapter` | `market/chain.py` | 按序尝试子源、独立熔断、写穿、全败时派生盘口 |
| `HealthRegistry` | `market/health.py` | 全平台共享的数据源成功/失败/冷却状态 |
| akshare 通道 | `market/akshare_source.py` | 内置主通道（免费、无需密钥）：多站点互为备份、周期重采样、盘口合成 |
| 第三方 Provider | `market/providers/*` | OANDA / Polygon / IB，未配置自动跳过 |
| 入库服务 | `market/ingest.py` | 从真实链路抓历史并写库（CLI 与 API 共用） |

**为什么本地优先**：回测结论依赖历史数据，上游接口改版会静默改变历史序列；落库后序列内容由我们自己掌控，
回测可复现。新鲜度窗口保证看盘时不会拿到过期数据（过期则自动改走上游）。
- 写入前执行数据质量门禁：时间、NaN/Inf、OHLC 关系、负量值和重复时间冲突；
  校验失败保留旧文件与旧 revision，并把失败写进同步任务结果。
- **注册表**：`registry.get_adapter(market)` 按 `QUANT_DATA_MODE` 组装：
  - `live` → 仅 `AkshareAdapter`
  - `sim` → 仅 `SimulatedAdapter`
  - `auto` → `ResilientAdapter(akshare, simulated)`，单点失败自动降级并标记 `degraded`
- **缓存**：`TTLCache` 提供 TTL + single-flight 合并；快照 3s、日线 60s、分钟线 15s、品种列表 600s。
- **统一契约**：无论数据源，前端只看到 `KlineBar / QuoteSnapshot / OrderBookResponse`。
- 时间契约：`data_as_of` 表示交易所本地数据截止时间（带偏移），`fetched_at`
  表示 UTC 抓取时间；本地回退报价沿用最后一根 K 线时间，不再伪装成实时更新。
- 新鲜度：`exchange-calendars` 提供真实交易日和收盘时间；日线必须覆盖最近一个
  已收盘交易日才算 `current`，中国春节等休市日不会因为固定 5 天窗口误判。
- **WebSocket**：`/api/v1/ws/quotes` 支持单连接多市场订阅和运行时改订阅；
  前端由全局 realtime store 合并自选、首页与详情页的标的集合，只维护一条连接，
  并处理心跳、指数退避重连和断线后的订阅恢复。后端 QuoteHub 再合并所有连接的
  报价与盘口订阅并集，同一轮只向上游请求一次，并按连接过滤、限流和有界队列分发；
  盘口推送按档位签名去重。

### 2. 策略面板

- **代码契约**：`akquant.Strategy` 子类 + 内联 `IntParam` / `FloatParam` / `BoolParam`
  参数；兼容入口为 `evaluate_signals` / `evaluate_weights` /
  `evaluate_portfolio_weights`，原生回调为 `on_bar` / `on_cross_section`。
- 前端 Monaco Editor 编辑，后端用 AST 提供行列级语法与策略契约诊断；参数表单由
  `ParamSpec` 自动生成，做到「改代码 → 诊断与参数表单自动更新」。
- 沙箱只允许导入 `akquant`、`numpy`、`pandas`、`talib`、`math`、`typing`，不允许文件、网络和子进程。
  标准技术指标统一使用 TA-Lib 计算。
- 调试接口 `/strategies/{id}/debug` 返回：信号点、尾部净值曲线、耗时、错误清单；勾选「保存」可把调试通过的代码落版本。

### 3. 策略管理

- `strategies` 表存元信息与当前状态，`strategy_versions` 存代码快照。
- 状态机：`draft → running → stopped → archived`，非法流转由 `ensure_transition` 拦截并返回 400。
- 版本操作：保存新版本、按版本回滚（回滚 = 以旧代码创建新版本，历史不可变）。

### 4. 回测

- 入参：时间区间 / 初始资金 / 手续费率 / 最小佣金 / 滑点 / 印花税 / 仓位比例 / 是否做空，以及可选的合约乘数、保证金率、手数和 tick 覆盖值。
- 流程：`load_bars → AKQuant Strategy 的 evaluate_* 兼容入口 → engine.run → 持久化 BacktestRun`。
- 长任务：`POST /backtests/jobs` 写入持久化队列，后台管理器按优先级和
  `backtest_max_concurrency` 并发执行，支持排队/运行中取消；完整结果仍写入
  `backtest_runs`，任务只保存状态、错误和 `run_id`。
- 部署模式：本地默认 `backtest_embedded_worker=true`，由 Web 进程消费队列；
  生产设置 `false` 后使用 `python -m app.worker` 独立消费，Web 重启不会中断任务。
- 多 worker：任务使用数据库原子条件更新领取，worker 持有任务租约并周期续租；
  只有当前 `worker_id` 能写终态。SQLite 使用 WAL + busy timeout，避免多个
  heartbeat / claim / cancel 操作互相阻塞。
- 输出：净值曲线、回撤序列、逐笔成交、`BacktestMetrics`（总/年化收益、年化波动、Sharpe、Sortino、Calmar、最大回撤及其持续期、胜率、盈亏比、换手率、总手续费）。
- 正式口径（`DomesticEventEngine`）：信号在下一根 K 线开盘成交，A 股执行 T+1、整手、涨跌停和印花税，期货执行合约乘数、保证金、平今手续费及逐日盯市。
- `FastVectorEngine` 仅用于信号预览和非国内市场估算，不应作为 A 股/期货正式结果。

### 5. 策略仿真运行中心

- 回测结果通过 `POST /backtests/{run_id}/publish-simulation` 发布；发布时冻结
  策略版本、源码和合并后的运行参数。
- 每次发布创建新的 `simulation_accounts`，旧账户标记为 `superseded`，重新设置
  名义本金或参数不会覆盖历史订单。
- 后台 `SimulationService` 按账户 `poll_interval_seconds` 求值，默认 1800 秒（30 分钟），
  可在发布 / 重新发布仿真时按账户覆盖。每轮执行前先按标签失效该账户的 K 线与快照缓存，
  强制拉取上游最新行情；服务启动时先恢复所有 `auto_start=true` 的账户，再进入轮询循环。
- 仿真执行器兼容信号、连续权重和组合权重三类策略入口。订单进入
  `simulation_orders`，完整目标计划进入 `simulation_signals`，净头寸进入
  `simulation_positions`，权益变化进入 `simulation_equity_points`。
- **A 股集合竞价统一口径**：所有 A 股仿真必须先通过 Fuyao
  `GET /api/a-share/auction/snapshot?stage=final` 获取竞价快照，再把竞价 OHLCV
  追加到历史日线后求值。竞价价同时作为撮合参考价；失败、`not_ready` 或缺少标的时
  拒绝执行，不降级到新浪今开或其它代理。历史日线仍可使用本地库、Fuyao、akshare 等链路。
- 行情没有出现新 K 线时不重复执行完整策略；运行中账户的闲置持仓盯市、损益和权益
  快照默认每 30 分钟更新一次（`simulation_pnl_refresh_seconds=1800`），成交发生时
  仍立即刷新账本。旧版默认的 300 秒快照配置会在服务启动时自动迁移到当前默认周期。
  损益曲线支持日线 / 小时线聚合，并按账户所在市场交易日历剔除周末与休市日。
- 期货行情统一走 AKShare：实时目录、K 线、快照与盘口派生不混用 IB 或新浪直连；
  本地库只保存 AKShare 下载结果，并作为回测历史缓存。
- A 股 / 期货沿用国内手数、T+1、保证金和费用规则；其它市场使用现金账户近似。
- `/runtime` 只展示仿真策略列表；单策略详情和信号历史分别由
  `/runtime/simulations/{id}`、`/runtime/simulations/{id}/signals` 提供。
  「实盘交易」当前只返回未接入说明。

## 数据流（一次回测）

```
用户点击「开始回测」
  → POST /api/v1/backtests {strategy_id, market, symbol, period, 费用参数…}
  → 启动同步已写入最新真实行情；回测走无模拟兜底的独立链路
  → StrategyRuntime.generate_signals() 受限命名空间执行用户代码
  → DomesticEventEngine.run() 计算账户、保证金、成交、净值与指标
  → 持久化 backtest_runs（含快照，可复现）
  → 返回 BacktestResult → 前端 ECharts 渲染收益曲线与回撤
```

## 扩展点

| 需求 | 扩展位置 |
| --- | --- |
| 接入新数据源（如 IB、CTP 行情） | 实现 `MarketAdapter`，在 `registry._build` 注册 |
| 策略格式与信号验证 | `app/services/strategy/akquant_resources/` + `runtime.py` |
| 接入 AKQuant 原生撮合作为第二基准 | `app/services/backtest/akquant_adapter.py`（后续扩展点） |
| 接入 NautilusTrader 高保真回测 | `app/services/backtest/nautilus_adapter.py` |
| 新增绩效指标 | `services/backtest/metrics.py` + `schemas/backtest.BacktestMetrics` |
| 新增策略模板 | `services/strategy/templates.py` |
| 扩展仿真撮合 / 资产规则 | `services/simulation/engine.py` |
| 实盘券商网关 | 新增独立实盘账户模型与网关适配器，不复用仿真账本 |
| 更换数据库（PostgreSQL） | 改 `QUANT_DATABASE_URL`，无需改代码 |
| 策略异步执行 / 任务队列 | 把 `backtests.run_backtest` 的执行段换成 Celery/ARQ 任务 |

## 工程约定

- 后端所有出入参使用 Pydantic v2 模型，接口不返回裸 dict（系统类接口除外）。
- 领域异常（`MarketDataError` / `StrategyError` / `StrategyManagerError`）统一在 `api/deps.http_error` 转换成 502/400/504。
- 回测结果与策略版本都以 JSON 快照落库，保证任何一次历史回测都能原样复现。
- 前端在 API 不可达时自动切到内置 mock 数据源，保证演示与离线开发体验：
  `api/http.ts::toFailure` 把「没有响应」以及「代理 / 网关 5xx（响应体为空、没有
  FastAPI 的 `detail`）」都判定为后端不可达，后台每 6 秒探活、恢复后由
  `App.vue` 重挂载当前页面自动换回真实数据；后端自己带 `detail` 的 5xx 仍按业务
  错误抛出，由页面给出错误提示与「重试」。mock 响应里的 `errors.offline` 只是
  离线说明，统一由顶部横幅展示，不再混进「区块未取到数据」清单（见
  `utils/format.ts::blockIssues`）。
- 前端颜色全部走 `styles/main.scss` 里的语义令牌（`--qp-*`），深浅色各自一套值；
  图表配色由 `utils/chartTheme.ts` 提供，组件不直接写颜色字面量。
