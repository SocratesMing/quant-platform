# 接口契约

基础路径：`/api/v1`。除系统接口外，所有响应为 JSON。

## 行情中心 `/markets`

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/markets` | – | 六大市场元数据（币种、时区、周期、默认品种、数据源） |
| GET | `/markets/search` | `keyword`、`market?`、`limit`（≤1000） | 跨市场品种搜索，前缀命中优先排序 |
| GET | `/markets/futures/catalog` | — | 期货交易所、分类、品种和主连合约目录 |
| GET | `/markets/bonds/yields` | — | 中国与美国 1Y–30Y 国债收益率曲线、日变动 BP 与 2s10s 利差 |
| GET | `/markets/bonds/yields/{region}/{tenor}/history` | `limit`（30–1000，默认 1000） | 单期限中美国债收益率日 OHLC K 线 |
| GET | `/markets/{market}/symbols` | `keyword?`、`limit`（≤1000） | 单市场品种列表 |
| GET | `/markets/{market}/kline` | `symbol`、`period`、`limit`、`start?`、`end?`、`adjust` | K 线 |
| GET | `/markets/{market}/quote` | `symbol` | 实时快照 |
| GET | `/markets/{market}/quotes` | `symbols`（可重复） | 批量快照 |
| GET | `/markets/{market}/orderbook` | `symbol`、`depth` | 盘口 |
| GET | `/markets/{market}/snapshot` | `limit` | 默认品种概览（首页卡片） |
| GET | `/markets/{market}/sentiment` | `limit`（3–50） | 市场情绪与资金概览（行情中心主面板） |

`/markets/search` 的 `limit` 上限为 1000，前端输入「600」这类代码前缀时可以一次拿全部
600 开头的股票（747 条），由 `el-select-v2` 虚拟滚动渲染，不会因为条目多而卡顿。

响应示例（市场情绪与资金，A 股为全市场口径）：

```json
{
  "market": "a_share",
  "name": "A 股",
  "as_of": "2026-09-19T14:36:01",
  "source": "akshare:A股全景(交易所统计/东财/同花顺)",
  "scope": "market",
  "scope_note": "交易所全市场统计口径（全市场涨跌家数 / 成交额 / 主力资金）",
  "sample_size": 5209,
  "threshold": 9.8,
  "breadth": {
    "total": 5209, "up": 3937, "down": 1109, "flat": 163,
    "up_ratio": 75.58, "avg_change_pct": null,
    "limit_up": 78, "limit_down": 1,
    "activity_ratio": 75.41, "real_change_pct": null
  },
  "capital": {
    "amount": 2077100295691.0, "volume": 0.0,
    "net_inflow": 57704000000.0, "net_inflow_pct": 4.05,
    "net_inflow_source": "同花顺-行业资金汇总", "net_inflow_note": "",
    "amount_top": [ /* 板块成交额榜 */ ]
  },
  "top_gainers": [ /* 涨停股池（领涨榜） */ ],
  "top_losers": [ /* 跌停股池（领跌榜） */ ],
  "sectors": [ /* 行业资金榜：main_net / main_pct / inflow / outflow / leader */ ],
  "note": "全市场口径：涨跌家数与两市成交额来自交易所统计，主力资金与板块资金来自东财 / 同花顺",
  "errors": {}
}
```

`scope` 表示口径，前端据此显示提示：

- `market`：全市场口径。A 股复用「A 股市场全景」的交易所统计；美股 / 港股在 akshare
  全市场快照可用时也走这条路径。
- `sample`：没有稳定全市场快照的市场（期货 / 贵金属 / 外汇，以及快照不可用时的美股 / 港股），
  统计本地字典里的主力品种样本，`sample_size` 为样本数，前端会提示「只反映样本情绪」。
- `unavailable`：本次一行数据都没取到，字段结构不变（前端无需分支）。

`avg_change_pct` 在 A 股全市场口径下为 `null`（交易所统计不提供个股平均涨跌幅），
非 A 股市场则给出样本算术平均。`capital.net_inflow` 只有 A 股有公开的主力资金口径，
其余市场为 `null` 并在 `net_inflow_note` 里说明。

国债收益率接口返回 `1Y` `2Y` `3Y` `5Y` `7Y` `10Y` `20Y` `30Y`
八个关键期限。每个期限包含当前收益率、上一交易日收益率和变动 `change_bps`；
每条曲线还包含 `spread_2s10s_bps`。中国曲线来自中国货币网 / 中债收盘收益率曲线，
美国曲线来自美国财政部官方日度收益率曲线。单个数据源不可用时，该曲线
`status=unavailable`，另一条曲线仍正常返回，并在 `warnings` 中说明。

点击债券期限行进入 `/detail/bond/{tenor}` 详情页。历史接口中的
`open/high/low/close` 均为国债收益率百分比（不是债券价格），数据来自新浪财经
中美国债收益率日 K；页面支持中国 / 美国切换、3 月 / 6 月 / 1 年 / 全部区间和
最近交易日 OHLC 明细。

`market` 取值：`a_share` `futures` `metals` `forex` `us_stock` `hk_stock`
`period` 取值：`1m` `5m` `15m` `30m` `60m` `1d` `1w` `1M`

响应示例（K 线）：

```json
{
  "market": "a_share",
  "symbol": "000001",
  "name": "平安银行",
  "period": "1d",
  "adjust": "qfq",
  "source": "akshare",
  "data_as_of": "2026-09-17T15:00:00+08:00",
  "fetched_at": "2026-09-19T06:36:01+00:00",
  "bars": [
    {"time": "2026-09-17T15:00", "open": 1450.0, "high": 1478.5,
     "low": 1442.1, "close": 1466.3, "volume": 31200.0,
     "amount": 45672300.0, "open_interest": 0.0}
  ]
}
```

K 线、报价和盘口统一区分两个时间：

- `data_as_of`：行情数据本身的截止时间，按交易所时区输出并带 UTC 偏移；
- `fetched_at`：本次访问本地库或上游并完成归一化的时间，使用 UTC。

本地行情回退报价的 `timestamp` 不再使用“当前抓取时间”，而是最后一根 K 线时间；
前端分别显示数据时间和抓取时间，避免收盘后或离线回退时误以为行情刚更新。
日线响应还包含 `freshness`：`current` 表示已覆盖最近一个已收盘交易日，
`stale` 表示落后，`unknown` 表示时间无法解析或日历不可用。交易所日历映射：
A 股 / 期货 / 贵金属 `XSHG`，港股 `XHKG`，美股 `XNYS`，外汇 `24/5`。

## WebSocket

`GET /api/v1/ws/quotes?market=a_share&symbols=600519,000001&interval=2`

```json
{"type": "quotes", "market": "a_share", "data": [ /* QuoteSnapshot[] */ ]}
```

上述单市场写法保持兼容。前端全局行情连接使用 `?wait=1&interval=2`，
建立连接后发送多市场订阅：

```json
{
  "type": "set",
  "subscriptions": [
    {"market": "a_share", "symbols": ["600519", "000001"]},
    {"market": "futures", "symbols": ["RB0"]}
  ],
  "orderbooks": [
    {"market": "a_share", "symbol": "600519", "depth": 5}
  ]
}
```

服务端回 `subscribed`，随后按市场发送 `quotes`；盘口变化时发送
`{"type":"orderbook","market":"a_share","data":[/* OrderBookResponse[] */]}`。
单个市场最多 50 个报价标的，每个客户端最多 10 个盘口，`depth` 限制为 1–10。
客户端可发送 `{"type":"ping"}`，服务端回复 `{"type":"pong"}`。

所有连接在服务端进入同一个 QuoteHub：每个刷新周期按市场求订阅并集，上游最多
请求一次，再按各连接自己的标的集合和刷新间隔分发。盘口按档位签名去重，
未变化时不重复推送。慢客户端使用最多 4 帧的有界队列，不会阻塞其他连接。

## 策略 `/strategies`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/strategies/templates` | 内置模板（双均线 / RSI / 唐奇安 / 动量） |
| GET | `/strategies` | 策略分页列表（`market`、`status`、`keyword`、`include_archived`） |
| POST | `/strategies` | 创建策略（可指定 `template`） |
| GET | `/strategies/{id}` | 详情：最新代码、参数表、全部版本、回测次数 |
| PATCH | `/strategies/{id}` | 更新元信息 / 状态 |
| DELETE | `/strategies/{id}` | 删除 |
| GET | `/strategies/{id}/versions` | 版本历史 |
| POST | `/strategies/{id}/versions` | 保存新版本（保存前自动校验代码） |
| POST | `/strategies/{id}/versions/{no}/rollback` | 回滚 |
| POST | `/strategies/{id}/actions/{start\|stop\|archive\|restore}` | 启停 / 归档 |
| POST | `/strategies/{id}/debug` | 调试：返回信号点、净值预览、参数表、耗时 |
| POST | `/strategies/validate` | 只校验代码并返回参数表 |
| POST | `/strategies/analyze` | AST 静态分析：返回行列诊断、函数契约、参数表与定义清单 |
| GET | `/strategies/{id}/workspace` | 策略工作目录：绝对 / 相对路径、文件树、可用编辑器、默认编辑器 |
| GET | `/strategies/{id}/workspace/file?path=` | 读单个文件（目录内相对路径，防穿越） |
| PUT | `/strategies/{id}/workspace/file` | 写文件；`strategy.py` 走版本校验并生成新版本，其余文件 400 |
| POST | `/strategies/{id}/workspace/open` | 用编辑器打开目录，body `{"editor": "vscode", "path": "versions/v1.py"}`；`?launch=false` 只回显命令不启动 |

创建请求示例：

```json
{"name": "双均线-茅台", "template": "dual_ma", "symbol": "600519",
 "params": {"fast": 5, "slow": 20}, "tags": ["趋势"]}
```

调试请求示例：

```json
{"code": "…", "params": {"fast": 8, "slow": 34},
 "market": "a_share", "symbol": "600519", "period": "1d",
 "limit": 400, "preview_bars": 120, "persist": true}
```

工作目录响应示例（`GET /strategies/2/workspace`）：

```json
{"strategy_id": 2, "name": "汾择时策略",
 "root": "D:\\Code\\quant-platform\\backend\\data\\strategies\\2-汾择时策略",
 "relative_root": "data/strategies/2-汾择时策略",
 "directory": "2-汾择时策略", "exists": true,
 "entries": [{"path": "strategy.py", "kind": "file", "parent": "", "language": "python",
              "editable": true, "size": 1827, "updated_at": "2026-09-20T13:30:15"}],
 "editors": [{"key": "vscode", "label": "VS Code", "available": true,
              "command": "C:\\App\\Microsoft VS Code\\bin\\code.cmd"}],
 "default_editor": "vscode", "editable_files": ["strategy.py"]}
```

## 回测 `/backtests`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/backtests` | 提交回测并同步等待结果（兼容旧客户端） |
| POST | `/backtests/jobs` | 创建持久化异步回测任务，返回 `202`；支持 `priority=-100..100` |
| GET | `/backtests/jobs` | 最近回测任务 |
| GET | `/backtests/jobs/{job_id}` | 任务状态、`run_id` 和错误信息 |
| POST | `/backtests/jobs/{job_id}/cancel` | 取消排队中或运行中的任务 |
| GET | `/backtests` | 回测列表（`strategy_id`、`market`、`status`、`keyword`、`page`、`page_size`） |
| GET | `/backtests/{run_id}` | 完整结果：净值、回撤、逐笔成交、日志 |
| DELETE | `/backtests/{run_id}` | 删除记录 |
| POST | `/backtests/validate-code` | 快速校验代码 |

请求示例：

```json
{
  "strategy_id": 1,
  "market": "a_share", "symbol": "600519", "period": "1d",
  "start": "2023-01-01", "end": "2026-09-01", "bars": 800,
  "initial_capital": 1000000, "commission_rate": 0.0003,
  "min_commission": 5, "slippage_bps": 1, "stamp_duty": 0.0005,
  "position_pct": 0.95, "allow_short": false, "engine": "domestic",
  "contract_multiplier": null, "margin_rate": null, "lot_size": null,
  "tick_size": null, "price_limit_pct": null,
  "commission_per_lot": 0, "close_today_commission_rate": 0,
  "enforce_price_limit": true,
  "params": {"fast": 5, "slow": 20}
}
```

异步任务请求体与 `/backtests` 相同。任务状态为
`queued / running / success / failed / cancelled`；成功后从 `run_id`
读取 `/backtests/{run_id}` 的完整结果。队列按 `priority` 降序、创建时间升序
调度，默认最大并发数由 `backtest_max_concurrency` 控制。运行中任务取消会终止
当前执行协程；排队任务取消后不会再被调度。

生产建议设置 `backtest_embedded_worker=false`，在 Web 进程外运行
`python -m app.worker`。worker 会从同一数据库领取排队任务，并轮询数据库中的
取消状态；Web 重启不影响独立 worker 继续执行。多个 worker 通过带条件的
`UPDATE ... RETURNING` 原子抢占任务，每个任务记录 `worker_id`、`attempts`、
`heartbeat_at` 和 `lease_expires_at`。worker 默认每三分之一租约周期续租；
租约过期的运行任务会被标记失败，避免同一任务重复执行产生两份回测结果。

当传入 `strategy_id` 时，`market/symbol/period/params` 默认取策略配置；只要请求体中显式出现这些字段，就以请求体为准。

`engine` 可取 `portfolio`（A股组合轮动）、`domestic`（单标的 A 股/期货）、
`fast`（预览）或 `nautilus`（可选依赖）。组合策略也可通过 `symbols` 传入候选池；
策略参数中的 `universe` 会在前端复用策略回测时自动生效。
A 股/期货正式回测要求真实行情；`sim` 和模拟来源的本地缓存会返回错误，
不会静默回退。合约乘数、保证金率等字段为空时按品种内置规则解析。

列表接口返回 `Page[BacktestRunSummary]`，每行含
`run_id` `name` `strategy_id` `engine` `market` `symbol` `period` `status`
`total_return` `sharpe_ratio` `max_drawdown` `trade_count` `duration_ms` `created_at`，
按 `created_at` 倒序排列。`keyword` 是模糊匹配，同时命中 `symbol` 与 `name`，
前端回测中心的搜索框（例如输入「600」）与 `/backtests/{run_id}` 报告页都由它驱动。

`GET /backtests/{run_id}` 在指标、净值、逐笔成交、日志之外还返回 `strategy_id`，
报告页据此实现「按原策略 + 原标的重新回测」。

结果指标字段：

`total_return` `annual_return` `benchmark_return` `excess_return` `annual_volatility`
`sharpe_ratio` `sortino_ratio` `calmar_ratio` `max_drawdown` `max_drawdown_duration`
`win_rate` `profit_factor` `trade_count` `avg_win` `avg_loss` `avg_holding_bars`
`turnover` `total_commission`

## 因子 `/factors`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/factors` | 自定义因子列表，按更新时间倒序 |
| POST | `/factors` | 创建因子 |
| GET | `/factors/{factor_id}` | 因子详情 |
| PUT | `/factors/{factor_id}` | 更新因子（名称、表达式、标的、阈值等） |
| DELETE | `/factors/{factor_id}` | 删除因子；历史回测保留并将 `factor_id` 置空 |
| POST | `/factors/{factor_id}/preview` | 计算因子值与目标仓位，返回曲线、覆盖率和信号统计 |
| POST | `/factors/{factor_id}/backtest` | 用因子信号执行回测并写入 `BacktestRun` |

创建请求示例：

```json
{
  "name": "20 日动量",
  "description": "收盘价相对 20 个周期前的变化",
  "expression": "close / close.shift(20) - 1",
  "method": "zscore",
  "market": "a_share",
  "symbol": "000001",
  "period": "1d",
  "adjust": "qfq",
  "window": 60,
  "long_threshold": 1.0,
  "short_threshold": -1.0,
  "allow_short": false,
  "bars": 500,
  "tags": ["动量"]
}
```

`method` 可取：

- `threshold`：直接用原始因子值与多空阈值比较；
- `zscore`：按 `window` 做滚动均值和标准差标准化；
- `percentile`：按 `window` 计算滚动百分位，阈值通常为 `0.2 / 0.8`。

表达式可使用 `open` `high` `low` `close` `volume` `amount` `open_interest`，
以及 `shift` / `rolling` / `ewm` / `pct_change` / `rank` 等白名单 Series 方法和常用
`np` 数值函数。禁止导入、文件、网络、对象属性逃逸与下划线特殊属性。

预览响应包含 `points[]`（`time` / `close` / `raw` / `value` / `signal`）与
`stats`（覆盖率、均值、标准差、最值、多空平根数、切换次数）。回测响应与普通
`BacktestResult` 相同，并额外带 `factor_id`；回测列表支持
`GET /backtests?factor_id={factor_id}` 过滤。

## 策略运行中心 `/runtime`

### 回测发布到仿真

`POST /backtests/{run_id}/publish-simulation`

```json
{
  "account_name": "双均线-茅台 · 仿真",
  "notional_capital": 500000,
  "params": {"fast": 5, "slow": 20},
  "execution": {
    "symbols": [],
    "auction_source": "fuyao",
    "poll_interval_seconds": 1800,
    "snapshot_interval_seconds": 1800,
    "history_bars": 800,
    "position_pct": 0.95,
    "allow_short": false,
    "commission_rate": 0.0003,
    "min_commission": 5,
    "slippage_bps": 1,
    "stamp_duty": 0.0005
  },
  "auto_start": true
}
```

只有成功且关联策略的回测可以发布。发布响应包含新仿真账户、被替代的历史账户 ID
以及兼容旧回测时的警告。每次发布都创建新账本，不覆盖旧订单、头寸和损益。

A 股仿真统一使用 Fuyao 官方集合竞价端点
`GET /api/a-share/auction/snapshot?stage=final`。竞价快照会追加为当天 OHLCV 参与
策略求值，并作为订单撮合参考价；`not_ready`、缺少标的或鉴权失败时整轮拒绝执行。
`auction_source` 当前只允许 `fuyao`，历史行情则仍由本地库/Fuyao/akshare 行情链提供。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/runtime/summary` | 仿真账户数量、权益、损益、订单与头寸汇总 |
| GET | `/runtime/simulations` | 当前仿真账户；`include_superseded=true` 包含历史发布 |
| GET | `/runtime/simulations/{id}` | 仿真账户详情 |
| POST | `/runtime/simulations/{id}/start` | 启动并设置 `auto_start=true` |
| POST | `/runtime/simulations/{id}/stop` | 停止并设置 `auto_start=false` |
| POST | `/runtime/simulations/{id}/run-once` | 立即执行一轮策略与撮合 |
| PUT | `/runtime/simulations/{id}/configuration` | 用新名义本金 / 参数发布新账本 |
| GET | `/runtime/simulations/{id}/positions` | 净头寸、可卖数量、浮动和已实现损益 |
| GET | `/runtime/simulations/{id}/orders` | 仿真订单；支持 `status`、`symbol`、`limit` |
| GET | `/runtime/simulations/{id}/signals` | 已落库策略信号；支持 `changed_only`、`symbol`、`limit` |
| GET | `/runtime/simulations/{id}/pnl` | 权益快照、回撤、已实现 / 浮动损益、敞口；`interval=daily/hourly` |
| GET | `/runtime/simulations/{id}/logs` | 仿真运行日志 |
| GET | `/runtime/live/status` | 实盘接入状态；当前固定 `available=false` |

服务启动时，所有 `status != superseded` 且 `auto_start=true` 的仿真账户会自动恢复运行。
每次策略求值都会把完整目标计划写入 `simulation_signals`，同一账户、同一 `signal_time`
只保存一次；信号记录包含各标的目标权重、参考价、数据源、是否发生变化及本轮订单数。
前端 `/runtime` 只展示仿真策略列表，`/runtime/simulations/{id}` 展示单个策略的运行状态，
`/runtime/simulations/{id}/signals` 直接打开该策略的信号历史。
仿真订单为行情价即时成交模型；A 股竞价单使用 Fuyao 最终竞价价并执行 T+1 和整手约束，
期货执行保证金与合约乘数，
其它市场使用现金账户简化规则。
`/runtime/simulations/{id}/pnl` 默认返回日线，可传 `interval=hourly`；两者都按对应
市场交易日历过滤，日线取每日最后一个快照，小时线取每个交易小时最后一个快照。

## 系统 `/system`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/system/health` | 健康检查 |
| GET | `/system/info` | 平台能力：适配器、引擎可用性、默认参数、缓存状态 |
| POST | `/system/cache/clear` | 清空缓存（可传 `prefix`） |
| GET | `/system/markets/{market}/status` | 单市场数据源状态：`status`（healthy/degraded）+ `sources`（各上游连续失败次数） |

## 数据管理 `/data`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/data/store` | 本地行情库概览：序列数、K 线总量、占用空间、逐条明细 |
| POST | `/data/store/ingest` | 下载历史数据入库（`market` + `symbols`，或 `all_markets=true`） |
| DELETE | `/data/store` | 清空本地库（可带 `market` / `symbol` / `adjust` 只删一部分） |
| GET | `/data/providers` | akshare / Fuyao / OANDA / Polygon / IB 可用性与每个市场的取数链路组成 |

入库请求与响应示例：

```json
{"market": "a_share", "symbols": ["000001", "300750"], "period": "1d", "start": "2018-01-01", "bars": 2000, "adjust": "qfq"}
```

`adjust` 可取 `none` / `qfq` / `hfq`，省略时股票类市场使用 `qfq`，
期货、贵金属和外汇使用 `none`。三种复权口径分别落盘，不会互相合并。
`start` 省略时读取设置页的历史起点；两者都为空时，日线从 `1990-01-01`
请求并由数据源按实际上市日返回，分钟线不强制历史起点。已有本地序列增量同步时
从本地水位开始，不会重复全量下载。
入库前会校验时间格式、有限数值、OHLC 高低关系、负成交量 / 成交额 / 持仓量
以及同时间戳冲突；任一序列校验失败时不会覆盖已有本地文件。`/data/store`
返回的每条序列包含最近 `validated_at`。

```json
{"requested": 2, "succeeded": 2, "failed": 0,
 "results": [{"market": "a_share", "symbol": "000001", "period": "1d", "adjust": "qfq", "ok": true,
              "rows": 2000, "start": "2018-01-02T00:00", "end": "2026-09-18T00:00",
              "source": "akshare:sina:stock_zh_a_daily", "error": ""}]}
```

旧版本只有 `market/symbol/period.parquet` 且 manifest 未记录复权方式，
启动时会迁移到 `adjust=unknown`；请求 `none/qfq/hfq` 时不会读取这类旧序列。

`data_mode=sim`（离线演示）时入库会被拒绝（400），避免离线环境意外访问外网。

## 数据同步 `/sync`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/sync/status` | 调度器、最近同步结果和当前 `active_job_id` |
| POST | `/sync/run` | 创建后台同步任务，返回 `202` 与任务状态；已有任务运行时复用当前任务 |
| GET | `/sync/events` | SSE 数据集变更流，支持 `Last-Event-ID` |
| GET | `/sync/jobs` | 最近同步任务，`limit` 默认 20 |
| GET | `/sync/jobs/{job_id}` | 任务阶段、进度、失败数和最终摘要 |

任务状态为 `queued / running / success / partial / failed / skipped / cancelled`。
阶段通常为 `symbols → history → finished`。前端轮询任务详情，不再占用一个最长
900 秒的 HTTP 请求。

只有序列内容真正变化时才发送 `dataset.changed` 事件：

```text
id: 12
event: dataset.changed
data: {"seq":12,"job_id":"...","dataset":{"market":"a_share","symbol":"600519","period":"1d","adjust":"qfq"},"revision":3,"changed_at":"..."}
```

后端同时按数据集标签清除对应 K 线 / 报价缓存；前端根据事件自动刷新当前打开
的同市场、同标的、同周期、同复权 K 线。

## A 股市场全景与详情页 `/ashare`

行情中心 A 股页签的卡片数据源，以及所有卡片下钻的详情页接口。
每个区块独立取数、独立降级，失败原因记录在响应的 `errors` 字段。

| 方法 | 路径 | 参数 | 说明 |
| --- | --- | --- | --- |
| GET | `/ashare/overview` | `limit_up_limit`、`sector_limit` | A 股全景（指数 / 涨跌停 / 资金 / 板块） |
| GET | `/ashare/index/{code}` | `limit` | 指数详情：实时快照 + 日线历史（`000001` → `sh000001`） |
| GET | `/ashare/index/{code}/constituents` | `limit`（0 = 全部） | 指数成分股：权重 + 近 5 / 10 日涨跌幅（科创50 等中证口径） |
| GET | `/ashare/sector` | `code?`、`name?`、`limit` | 板块详情：板块概况 + 成分股 |
| GET | `/ashare/breadth` | `limit` | 涨跌分布详情：活跃度 + 涨停 / 跌停股池 |
| GET | `/ashare/fund-flow` | `days` | 资金流详情：最新明细 + 历史序列 |
| GET | `/ashare/stock/{symbol}` | — | 个股详情：公司简况 + 财务信息 + 资金流入流出 |

- 指数代码支持裸代码（`000001` / `399006` / `899050`）与带前缀代码（`sh000001`）。
- 板块 `code` 优先生效（新浪 label，如 `hangye_ZA03` / `gn_bjgn`），
  只给 `name` 时按行业 / 概念板块名反查（含「国标行业名 ↔ 俗称」的包含匹配兜底）。
- 个股 / 期货等品种详情页复用 `/markets/{market}/kline|quote|orderbook`，
  前端路由为 `/detail/stock/{symbol}?market=a_share`。

### 成分股与权重 `/ashare/index/{code}/constituents`

权重取自中证指数官方口径（`index_stock_cons_weight_csindex`，科创50 = `000688`，
权重合计约 100）；取不到权重时依次回落 `index_stock_cons_csindex` 与东财
`index_stock_cons`，此时 `has_weight=false`、`weight=null`。

成分股行情分两段补齐：最新价 / 今日涨跌幅 / 成交额走新浪批量行情，
近 5 日 / 近 10 日涨跌幅走新浪轻量日线（`datalen=11`，**不复权**口径）。
`members[]` 字段：`rank`、`symbol`、`name`、`weight`、`price`、`change_pct`、
`change_pct_5d`、`change_pct_10d`、`amount`；停牌或上市不足 11 个交易日的
成分股区间涨跌幅为 `null`。成分股超过 `ENRICH_CAP`（100）只时只对权重靠前的
若干只补算区间涨跌幅，并在 `errors.constituents` 说明。

### 个股详情 `/ashare/stock/{symbol}`

三个区块各自取数、各自降级（`errors` 里按 `profile` / `financial` / `fund_flow` 分列）：

| 区块 | 上游 | 说明 |
| --- | --- | --- |
| `profile` | 巨潮 `stock_profile_cninfo` + 同花顺 `stock_zyjs_ths` | 公司全称 / 行业 / 上市日期 / 法人 / 注册资本 / 主营 / 经营范围 / 公司简介 / 入选指数 |
| `financial` | 同花顺 `stock_financial_abstract_ths`（按报告期） | 最近 12 期的营收 / 净利及同比、EPS、ROE、毛利率、净利率、负债率等 |
| `fund_flow` | 新浪成交分布 `MoneyFlow.ssl_qsfx_lscjfb` | 今日四档（超大单 / 大单 / 中单 / 小单）流入流出、主力净额、近 3/5/10/20 日累计、逐日明细 |

- 资金流口径经实测自洽：`netamount == r0_net + r1_net + r2_net + r3_net`，
  其中 `rX` 为该档成交额、`rX_net` 为该档净额，故
  `流入 =（成交额 + 净额）/ 2`、`流出 =（成交额 - 净额）/ 2`；主力 = 超大单 + 大单。
- 上游一律避开东财 `push2` 集群（`stock_individual_info_em` /
  `stock_individual_fund_flow` 都走它），该集群在部分网络下会被直接断连。
- 公司简况 / 财务缓存 1 小时，资金流随行情缓存 TTL 刷新。

## 错误语义

| 状态码 | 场景 |
| --- | --- |
| 400 | 策略代码错误、状态流转非法、参数不合法 |
| 404 | 策略 / 回测记录不存在 |
| 502 | 行情源不可用或返回空数据 |
| 504 | 策略执行超时 |

错误体统一为 `{"detail": "可读错误信息"}`。

## 设置（/api/v1/settings）

### `GET /settings`

读取配置。敏感项以掩码返回（例如 `sk-a****9f2c`），并附带 `configured` 与
`source`（`stored` / `env` / `default`）；同时返回安全存储信息与分组元数据，
可直接驱动设置页渲染。

```json
{
  "groups": [
    {"key": "llm", "label": "大模型", "description": "...", "fields": [
      {"key": "llm.provider", "kind": "enum", "value": "opencode_go",
       "configured": true, "source": "stored"},
      {"key": "llm.base_url", "kind": "str", "secret": false,
       "value": "https://opencode.ai/inference/go/openai/v1",
       "configured": true, "source": "stored"},
      {"key": "llm.api_key", "kind": "str", "secret": true,
       "value": "sk-a****9f2c", "configured": true, "source": "stored"}
    ]}
  ],
  "security": {"encryption": "fernet(AES-128-CBC + HMAC)", "key_source": "file",
               "key_file": "...\\.settings.key", "settings_file": "...\\settings.json",
               "updated_at": "2026-09-18T23:16:31"},
  "llm": {
    "configured": true,
    "provider": "opencode_go",
    "provider_label": "OpenCode Go",
    "base_url": "https://opencode.ai/inference/go/openai/v1",
    "model": "kimi-k3"
  },
  "llm_providers": [
    {"id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
     "models": ["deepseek-chat", "deepseek-reasoner"], "requires_api_key": true},
    {"id": "opencode_go", "label": "OpenCode Go",
     "base_url": "https://opencode.ai/inference/go/openai/v1",
     "models": ["deepseek-v4.1-flash", "kimi-k3", "glm-5.3"]},
    {"id": "custom", "label": "自定义 / OpenAI 兼容", "base_url": "", "models": []}
  ],
  "stored_fields": ["llm.provider", "llm.base_url", "llm.api_key"]
}
```

### `PUT /settings`

增量提交并**立即生效**（清空行情缓存 + 重建行情适配器 + 重建问答 Agent）。

```json
{"values": {"llm.provider": "custom",
            "llm.base_url": "https://gateway.example.com/v1",
            "llm.api_key": "sk-..."},
 "clear": ["polygon.api_key"]}
```

- 未出现在 `values` 中的项保持不变；
- 已保存项取保存值，未保存项回落「环境变量 → 默认值」；
- 敏感值等于当前掩码时视为「未修改」，不会把掩码写成新密钥。

### `POST /settings/test`

```json
{"target": "llm"}
{"target": "polygon", "market": "us_stock", "symbol": "AAPL"}
```

返回 `{"target": "llm", "ok": true, "message": "...", "elapsed_ms": 812.3, "detail": {}}`。

## AI 问答（/api/v1/agent）

### `GET /agent/status`

返回 `framework`（`deepagents`）、`framework_version`、`configured`、`model`、
`auto_backtest`、`auto_save_strategy`、`default_bars`、`hint`。

### `POST /agent/chat`

请求体：

```json
{"message": "用 RSI 做 EURUSD 小时级反转策略",
 "market": "forex", "symbol": "EURUSD", "period": "60m", "bars": 500,
 "thread_id": "qa-abc123", "auto_backtest": true, "save_strategy": true}
```

响应为 `text/event-stream`，事件类型：
`stage` / `session` / `tool` / `token` / `code` / `strategy` / `backtest` /
`message` / `warning` / `error` / `done`，字段含义见
[agent-and-settings.md](agent-and-settings.md)。

`backtest` 事件的 `run_id` 可直接用于 `GET /backtests/{run_id}`，
`strategy` 事件的 `id` 可直接用于 `GET /strategies/{id}`。

### `GET /agent/sessions`

历史会话列表（按 `updated_at` 倒序，`limit` 默认 30）：每项含
`id` / `thread_id` / `title` / `market` / `symbol` / `period` / `mode` /
`turn_count` / `preview` / `created_at` / `updated_at`。

### `GET /agent/sessions/{id}`

单个会话详情：在摘要字段外多一个 `turns` 数组，每轮为
`seq` / `question` / `status` / `payload` / `created_at`；
`payload` 里是这一轮的代码（`code` / `validated` / `param_specs`）、
助手说明、`strategy_id` 与回测快照（`result.metrics` / `result.equity_curve` / `result.trades`），
前端据此原样回放出当时的问答。会话不存在返回 404。

### `DELETE /agent/sessions/{id}` / `DELETE /agent/sessions`

删除单条会话（返回 `{"ok": true}`，不存在 404）或清空全部（返回 `{"removed": n}`）。
每一轮问答（含客户端中途断开）都会落库，所以历史会话在刷新与重启后依然存在。
