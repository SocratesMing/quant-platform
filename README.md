# Quant Research Platform · 量化研究平台

一个面向多市场（A 股 / 期货 / 贵金属 / 外汇 / 美股 / 港股）的量化研究平台：
统一行情中心 + 策略开发调试面板 + 策略生命周期管理 + 高保真回测。

| 层 | 技术选型 |
| --- | --- |
| 前端 | Vue 3 + TypeScript + Vite + Pinia + Vue Router + Element Plus + ECharts + Monaco Editor |
| 后端 | Python 3.11 + FastAPI + Pydantic v2 + SQLAlchemy 2.0 (async) + SQLite |
| 依赖管理 | 后端 `uv`，前端 `npm` |
| 策略/回测框架 | **AKQuant `Strategy` 源码格式** + DomesticEventEngine（A 股/期货默认）+ FastVectorEngine（预览）+ 可选 NautilusTrader |

## 目录结构

```
quant-platform/
├── backend/                 # FastAPI 服务（uv 管理）
│   ├── app/
│   │   ├── api/v1/          # markets / strategies / backtests / system 路由
│   │   ├── core/            # 配置、缓存、日志
│   │   ├── db/              # SQLAlchemy 模型与会话
│   │   ├── schemas/         # Pydantic 出入参
│   │   └── services/
│   │       ├── market/      # 行情链路：本地库 + 第三方源 + akshare + 合成兜底
│   │       │   ├── providers/   # Fuyao / OANDA / Polygon / IB（akshare 为内置主通道）
│   │       │   ├── store.py     # 本地 Parquet 行情库
│   │       │   ├── chain.py     # 数据源优先级链与写穿
│   │       │   └── health.py    # 数据源健康度与熔断
│   │       ├── strategy/    # 策略模板、沙箱运行、版本管理
│   │       └── backtest/    # 国内规则事件引擎、向量化预览、Nautilus 适配
│   ├── tests/
│   └── pyproject.toml
├── frontend/                # Vue 3 单页应用
│   └── src/{api,components,layouts,router,stores,types,views}
└── docs/                    # 架构说明、框架选型、API 契约
```

## 快速开始

### 1. 后端

```powershell
cd quant-platform/backend
uv sync                  # 安装运行依赖（含 akshare）
uv sync --extra dev      # 可选：测试与 lint 依赖
uv run uvicorn app.main:app --reload --port 8081
```

接口文档：http://127.0.0.1:8081/docs

策略源码统一使用 AKQuant 类格式：

```python
from akquant import IntParam, Strategy

class AkQuantStrategy(Strategy):
    fast = IntParam(5, ge=2, le=120, title="快线周期")

    @classmethod
    def evaluate_signals(cls, df, params):
        ...

    def on_bar(self, bar):
        ...
```

`evaluate_signals` / `evaluate_weights` / `evaluate_portfolio_weights` 是平台兼容
入口，用于保持现有国内回测结果；`on_bar` / `on_cross_section` 可直接用于 AKQuant
原生回测和 paper 仿真。策略代码中的 MA、EMA、RSI、MACD、BOLL、KDJ、ATR、CCI、
WILLR 等标准技术指标统一通过 `TA-Lib` 计算；行情图表仍由 `klinecharts` 内置指标绘制。

A 股策略仿真统一先调用 Fuyao
`GET /api/a-share/auction/snapshot?stage=final` 获取官方集合竞价快照，竞价 OHLCV
会追加到历史日线后参与求值，竞价价同时作为撮合参考价。竞价未就绪、缺少标的或鉴权
失败时拒绝执行，不回退到新浪今开等代理数据；历史 K 线仍可使用本地库、Fuyao、
akshare 等行情链。

迁移一致性验证：

```powershell
cd backend
uv run python scripts/verify_akquant_migration.py verify
```

当前本机基线覆盖 35 个工作区策略 + 7 个内置模板，42/42 通过：信号/权重、
指标、净值曲线和逐笔成交与迁移前一致。工作区位于 `backend/data/strategies`，
不随仓库分发；干净检出/CI 只校验 7 个内置模板，全量校验请在本机执行上面的命令。
详细说明见 [docs/akquant-migration.md](docs/akquant-migration.md)。

可选：启用 NautilusTrader 高保真回测引擎

```powershell
uv sync --extra nautilus
```

默认 Web 进程内嵌回测 worker。生产环境可把
`backtest_embedded_worker` 设为 `false`，再单独启动 worker：

```powershell
uv run python -m app.worker
```

独立 worker 和 Web 进程必须使用同一个 `database_url`；开启独立 worker 时不要再同时
启用 Web 内嵌 worker。若需要多个独立 worker，它们可以共享队列：
任务通过数据库原子 UPDATE 抢占，并由 `backtest_worker_lease_seconds` 心跳租约
保护；SQLite 会自动启用 WAL 和 5 秒 busy timeout。

### 2. 前端

```powershell
cd quant-platform/frontend
npm install
npm run dev            # http://127.0.0.1:5175
```

开发模式下 Vite 将 `/api` 与 `/ws` 代理到 `http://127.0.0.1:8081`。
若后端未启动，前端会自动切换到内置 mock 数据源，界面依然可完整体验。

界面默认使用 TradingView 风格的**深色终端**，并支持完整的浅色主题：右上角切换，
选择写入 `localStorage`，并在首屏渲染前应用，避免闪烁。K 线、净值曲线与代码编辑器
都会跟随主题换色；行情涨跌沿用国内习惯，红色表示上涨、绿色表示下跌。

### 3. 一键脚本

```powershell
# 后台常驻（推荐）：脱离终端运行，关掉终端也不影响；pid 与日志落在 logs/
./scripts/serve.ps1                     # 启动前后端
./scripts/serve.ps1 status              # 看状态（pid / 端口 / HTTP 探活）
./scripts/serve.ps1 restart -Target backend
./scripts/serve.ps1 start -Target backend -Reload   # 后端带热重载
./scripts/serve.ps1 stop

# 前台运行（调试用，会占用当前终端）
./scripts/dev.ps1 -Target backend
./scripts/dev.ps1 -Target frontend
```

> `serve.ps1` 与 `dev.ps1` 都以 **UTF-8 BOM** 保存：Windows PowerShell 5.1 会把无 BOM 的
> `.ps1` 按 ANSI 解码，中文注释会连带吞掉紧随其后的引号，导致脚本直接解析失败。
> 用编辑器另存时请留意保留 BOM。

### 登录 Windows 自动启动

```powershell
# 注册：当前用户登录后延迟 30 秒启动前后端（任务名 QuantPlatformAutoStart）
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action install

# 查看任务与下次运行时间
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action status

# 立即按自启逻辑跑一次（方便验证）
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action run

# 删除自启任务（不会停止当前服务）
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action remove
```

自启脚本是 `scripts/autostart.ps1`，它会调用 `serve.ps1 start`；启动日志在
`logs/autostart.log`，服务日志与 pid 仍在 `logs/` 下。自启时会把启动行情同步改为
后台模式（`QUANT_SYNC_BLOCK_STARTUP=false`），避免登录后因数据源慢而卡住后端启动；
后台仍会立即同步一次，之后按 `sync_interval_minutes` 周期运行。

前端顶部出现「后端不可达 · 已切换本地演示数据」时，先 `./scripts/serve.ps1 status`
确认后端是否在跑；后端恢复后页面会在数秒内自动切回真实数据，无需刷新。

### 4. 初始化本地行情库（强烈建议）

把历史数据下载到本地后，回测读本地数据，**上游接口改版或限流都不会改变历史回测结果**：

```powershell
cd backend
uv run python scripts/download_history.py --all-markets --verify
uv run python scripts/download_history.py --market a_share --symbols "600519,000001"
uv run python scripts/download_history.py --market a_share --start 2018-01-01
```

日线历史起点默认留空，表示从股票上市日 / 数据源最早可得日期开始；显式传入
`--start YYYY-MM-DD` 可覆盖全局设置。已有本地序列的日常同步仍从本地最后一条
K 线的水位继续，只有首次下载、全量校准或手动下载时才回补完整历史。

## 数据模式

后端通过 `QUANT_DATA_MODE` 控制行情来源：

| 取值 | 行为 |
| --- | --- |
| `live`（默认） | 仅使用真实行情源，接口异常直接报错；正式回测强制使用真实来源 |
| `auto` | 真实源优先，失败时允许界面降级为合成行情；正式回测仍拒绝模拟数据 |
| `sim` | 全部使用合成行情，离线演示 / 单元测试 |

```powershell
$env:QUANT_DATA_MODE = "sim"
uv run uvicorn app.main:app --reload
```

默认会在服务就绪前阻塞同步最新真实行情：标的字典先刷新，A 股 / 期货默认品种
始终按本地最后一条 K 线的水位增量抓取最新日线，本地额外研究序列仅在超过新鲜度阈值时补拉。必需市场任一目标
刷新失败就拒绝启动；只有离线测试环境才应关闭 `sync_block_startup`。
前复权 / 后复权序列每 `sync_full_refresh_days`（默认 7 天）自动全量校准一次，
以处理除权除息造成的历史价格重算。

正式回测默认启用 `backtest_require_real_data=true`，会同时拒绝 `sim` 来源和
本地清单中标记为模拟来源的 Parquet 数据。

实时行情自检（逐市场打印 K 线 / 快照 / 盘口的成功情况与耗时）：

```powershell
cd backend
$env:QUANT_DATA_MODE = "live"
uv run python scripts/check_live_markets.py
```

## 六大市场

| 市场 key | 中文名 | 代表品种 | 行情来源 |
| --- | --- | --- | --- |
| `a_share` | A 股 | 000001 平安银行、300750 宁德时代 | 东财 → **新浪** → 合成 |
| `futures` | 期货 | RB0 螺纹、IF0 沪深300、AU0 沪金；行情中心按交易所 / 分类 / 品种导航 | **AKShare**（期货目录 / 日线 / 分钟线） |
| `metals` | 贵金属 | Au99.99、Ag(T+D)、XAUUSD | **上金所** + 东财外盘 + 合成 |
| `forex` | 外汇 | EURUSD、USDCNH、GBPUSD | 东财 → **中行牌价**（人民币交叉盘）→ **欧洲央行参考汇率**（主要外币对） |
| `us_stock` | 美股 | AAPL、NVDA、TSLA | 东财 → **新浪** → 合成 |
| `hk_stock` | 港股 | 00700 腾讯、09988 阿里 | 东财 → **新浪** → 合成 |

每个市场都配置了多个上游，按顺序尝试，`source` 字段会记录真实来源
（例如 `akshare:sina:stock_zh_a_daily`）。某个上游连续失败 3 次会被熔断 120 秒，
避免每次请求都等它超时；行情源健康状态见 `/api/v1/system/markets/{market}/status`。

**周期覆盖**：A 股 / 期货 / 美股 / 港股支持分钟线与日线；贵金属与外汇只有公开的日线数据源，
请求分钟线时会明确报错，`auto` 模式下降级为合成行情。周线、月线由日线本地重采样得到。

## 数据源与本地行情库

### 取数优先级

```
历史/K 线：本地库 → 已配置的第三方源(Fuyao/OANDA/Polygon/IB) → akshare
实时快照 ：已配置的第三方源 → akshare → 本地库（标记 stale）

期货是统一数据源例外：实时目录、K 线、快照和盘口派生只使用 AKShare，不接 IB，
也不再优先读取本地库。回测允许读取已由 AKShare 下载并落库的本地历史数据。
搜索     ：第三方源 → akshare → 本地库 → 内置目录
```

- **本地库**：[store.py](backend/app/services/market/store.py) 用 Parquet 落盘 + JSON 清单，按时间去重合并，支持增量补数据；
- **写穿**：远程取数成功后自动落库（`QUANT_STORE_WRITE_THROUGH`），历史数据越用越全；
- **熔断**：[health.py](backend/app/services/market/health.py) 记录每个上游的失败次数与冷却时间，避免逐请求等超时；
- **周期重采样**：日线以上与 1 分钟到多分钟都在本地聚合，减少对上游周期的依赖。

### 数据通道（akshare 内置，第三方源不配置就自动跳过）

| 环境变量 | 数据源 | 覆盖市场 | 说明 |
| --- | --- | --- | --- |
| 无需配置 | **akshare** | A 股、期货、贵金属、外汇、美股、港股 | 内置主通道，免费开源、无需 API Key；文档 <https://akshare.akfamily.xyz/index.html> |
| `QUANT_FUYAO_API_KEY`（也可在设置页填写） | **同花顺 Fuyao** | A 股 | 通过官方 `marketdb` Python SDK 取日线；Key 在 <https://fuyao.aicubes.cn/admin/> 签发 |
| `QUANT_OANDA_TOKEN` + `QUANT_OANDA_ACCOUNT_ID` | OANDA v20 | 外汇、贵金属 | 纯 HTTP，无额外依赖；`QUANT_OANDA_ENV=practice\|live` |
| `QUANT_POLYGON_API_KEY` | Polygon.io | 美股 | 纯 HTTP；免费档仅 EOD |
| `QUANT_IB_ENABLED=true` + TWS/Gateway | Interactive Brokers | 外汇、贵金属、美股 | 需要 `uv sync --extra ib` |

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QUANT_STORE_ENABLED` | `true` | 关闭后不读写本地库 |
| `QUANT_HISTORY_START_DATE` | 空 | 日线首次下载 / 全量校准起点；空值表示上市以来或数据源最早数据，格式 `YYYY-MM-DD` |
| `QUANT_STORE_DIR` | `backend/data/store` | 本地库目录 |
| `QUANT_STORE_WRITE_THROUGH` | `true` | 远程取数成功后写穿到本地库 |
| `QUANT_STORE_DAILY_STALENESS_DAYS` | `5` | 日线本地数据超过该天数视为过期，改用上游 |
| `QUANT_SYNC_BLOCK_STARTUP` | `true` | 服务就绪前等待最新真实行情同步完成 |
| `QUANT_STARTUP_SYNC_REQUIRED` | `true` | 必需市场没有真实数据时拒绝服务就绪 |
| `QUANT_BACKTEST_REQUIRE_REAL_DATA` | `true` | 正式回测是否拒绝模拟 / 降级行情 |
| `QUANT_STORE_INTRADAY_STALENESS_HOURS` | `48` | 分钟线的新鲜度窗口 |
| `QUANT_AKSHARE_ENABLED` | `true` | 是否启用内置 akshare 通道 |
| `QUANT_AKSHARE_PREFER` | `auto` | akshare 站点偏好：`auto` / `em`（东方财富优先）/ `sina`（新浪优先） |
| `QUANT_AKSHARE_TIMEOUT` | `20` | 单次 akshare 取数超时（秒） |
| `QUANT_AKSHARE_SPOT_TTL` | `60` | 全市场快照缓存（秒） |

数据源状态与链路：`GET /api/v1/data/providers`；本地库概览：`GET /api/v1/data/store`；
下载入库：`POST /api/v1/data/store/ingest`。前端首页的「数据源与本地行情库」面板可直接下载、清空并查看入库明细。

Fuyao 在设置页保存后立即热生效。A 股日线会优先走官方 SDK，SDK 不支持分钟线、
Level-2 盘口或非 A 股数据时标记为未命中，并继续尝试 akshare，不会伪造能力。

## 因子研究

左侧「因子研究」页面可保存自定义单标的因子。因子公式是受控的
pandas / numpy 表达式，例如：

```text
close / close.shift(20) - 1
(high - low) / close
volume / volume.rolling(20).mean()
```

支持原始阈值、滚动 Z-Score 和滚动分位三种信号规则。滚动窗口只使用当前及历史数据，
目标仓位由现有回测引擎在下一根 K 线执行，并统一记录费用、成交、净值、回撤与指标。
因子定义保存在 `factors` 表，回测结果写入 `backtest_runs.factor_id`，可在回测报告页
继续查看。表达式白名单禁止导入、文件、网络、对象属性逃逸与下划线特殊属性。

接口见 [docs/api.md](docs/api.md#因子-factors)，设置与安全存储见
[docs/agent-and-settings.md](docs/agent-and-settings.md)。

## 策略运行中心

`/runtime` 分为「仿真交易」与「实盘交易」两个入口。实盘当前只保留明确的未接入状态；
仿真已具备从回测发布的完整流程：

1. 打开成功的策略回测报告，点击「发布到仿真」；
2. 重新确认仿真名义本金、策略运行参数、轮询 / 快照频率和费用参数；
3. 发布时冻结回测对应的策略版本与代码快照，生成独立仿真账本；
4. 服务启动后自动恢复所有 `auto_start=true` 的仿真账户（主动停止会同时关闭自动启动）；
5. `/runtime` 只展示仿真策略列表，点击策略进入独立运行页；运行页包含账户状态、当前目标、
   已落库信号、订单、净头寸、逐时权益、损益、敞口和运行日志。

每次策略求值都会按 `signal_time` 将完整目标计划写入 `simulation_signals`，重复执行同一根
K 线不会重复写入。每次重新发布都会创建新账本，旧账户转为 `superseded` 历史版本，
信号、订单、头寸和损益均不会被覆盖。
统一仿真执行器兼容当前所有策略入口：`evaluate_signals` / `generate_signals`、
`evaluate_weights` / `generate_weights`、`evaluate_portfolio_weights` /
`generate_portfolio_weights`。A 股 / 期货沿用国内手数、T+1、保证金与费用规则；
其它市场使用现金账户简化规则。

### A 股 / 期货回测规则

默认的 `domestic` 引擎在下一根 K 线开盘成交，并按逐笔现金流与逐日盯市计算净值：

- A 股：100 股整手（科创板 200 股起）、T+1、涨跌停拦截、卖出印花税和最低佣金；
- 期货：品种合约乘数、默认保证金率、最小变动价位、买卖双向、平今手续费和保证金不足强平；
- API 可通过 `contract_multiplier`、`margin_rate`、`lot_size`、`tick_size` 等字段覆盖默认规则。
- 主连行情仍不包含真实换月成交价差，正式研究应使用单合约或额外计入换月成本。

`fast` 仅用于毫秒级信号预览；外汇、贵金属、美股、港股会自动使用 `fast`。

### 多标的个股 / ETF 组合策略

平台内置两套多标的策略，每套提供 10 个参数方案：

- **个股跟随**：沪深300流动池内按放量倍数、突破质量、量价质量、多周期动量与趋势共振打分；
  结合沪深300趋势和大盘成交量过滤，允许空仓，并执行止盈、止损、移动止损与最长持有期。
- **ETF资金流**：对宽基、行业、跨境、商品和债券 ETF 计算成交额加权 OHLC 资金流、
  短中期资金流变化、成交扩张和动量因子；同样支持大盘量能过滤、止盈止损和空仓。

策略成交记录包含股票代码、名称和所属板块。ETF 资金流是日线 OHLCV 可复现代理，
不是基金申赎份额的官方净流入；研究结论因此在报告中明确标注。

```powershell
cd backend
uv run python scripts/prepare_strategy_research.py --stocks 80
uv run python scripts/seed_portfolio_strategies.py
```

回测默认覆盖 `2024-10-24 → 2026-10-23`，候选池和板块映射写入
`data/cache/research_universe.json`，20 份报告摘要写入
`data/cache/strategy_reports.json`。

## 核心接口速览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/markets` | 市场元数据 |
| GET | `/api/v1/markets/search?keyword=` | 跨市场品种搜索 |
| GET | `/api/v1/markets/{market}/sentiment?limit=` | 市场情绪与资金（行情中心主面板） |
| GET | `/api/v1/markets/{market}/kline` | K 线（周期/区间/复权） |
| GET | `/api/v1/markets/{market}/quote` | 实时快照 |
| GET | `/api/v1/markets/{market}/orderbook` | 盘口五档 |
| WS | `/api/v1/ws/quotes?symbols=` | 行情推送 |
| GET | `/api/v1/ashare/stock/{symbol}` | 个股详情：公司简况 + 财务信息 + 资金流入流出 |
| GET | `/api/v1/ashare/index/{code}/constituents` | 指数成分股：权重 + 近 5 / 10 日涨跌幅（科创50 等） |
| GET/POST | `/api/v1/strategies` | 策略列表 / 创建 |
| POST | `/api/v1/strategies/{id}/versions` | 保存新版本 |
| POST | `/api/v1/strategies/{id}/actions/{start\|stop\|archive}` | 启停与归档 |
| POST | `/api/v1/strategies/{id}/debug` | 参数调试 + 信号预览 |
| GET | `/api/v1/strategies/{id}/workspace` | 策略目录（文件树 + 可用编辑器） |
| PUT | `/api/v1/strategies/{id}/workspace/file` | 写入 `strategy.py`（保存即生成新版本） |
| POST | `/api/v1/strategies/{id}/workspace/open` | 用 VS Code / 资源管理器等打开目录 |
| POST | `/api/v1/backtests` | 提交回测 |
| GET | `/api/v1/backtests` | 回测列表（`strategy_id` / `market` / `status` / `keyword`，`keyword` 支持标的代码或名称模糊匹配） |
| GET | `/api/v1/backtests/{run_id}` | 回测结果（收益曲线 / 回撤 / 指标 / 逐笔成交 / 日志） |
| POST | `/api/v1/backtests/{run_id}/publish-simulation` | 将成功回测发布到仿真，并重设名义本金 / 参数 |
| GET | `/api/v1/runtime/simulations` | 仿真账户列表 |
| POST | `/api/v1/runtime/simulations/{id}/run-once` | 立即执行一轮仿真 |
| GET | `/api/v1/runtime/simulations/{id}/positions` | 仿真头寸 |
| GET | `/api/v1/runtime/simulations/{id}/orders` | 仿真订单 |
| GET | `/api/v1/runtime/simulations/{id}/signals` | 仿真策略信号历史 |
| GET | `/api/v1/runtime/simulations/{id}/pnl` | 仿真权益与持仓损益 |

完整契约见 [docs/api.md](docs/api.md)。

## 本地行情分析系统

```powershell
cd backend
uv run main.py        # 统一读取 config.yaml 后启动，默认 http://127.0.0.1:8081
```

| 能力 | 入口 |
| --- | --- |
| 统一配置 | `backend/config.yaml`（环境变量 `QUANT_*` 可覆盖） |
| parquet 行情库 | `backend/data/store/<市场>/<品种>/<周期>/<复权>.parquet`（`none` / `qfq` / `hfq` 独立存储；旧库迁移为 `unknown`） |
| 标的字典与搜索 | `data/cache/symbols.parquet`，`GET /api/v1/markets/search`（`limit≤1000`，输入「600」可列全 600 开头的股票）；全站标的输入框统一为 `SymbolSearch` 搜索组件 |
| 市场情绪与资金 | 行情中心主面板：涨跌家数 / 涨停跌停 / 成交额 / 主力净流入 / 领涨领跌 / 板块资金榜（A 股为全市场口径） |
| 中美国债收益率 | 行情中心「债券」页签：1Y / 2Y / 3Y / 5Y / 7Y / 10Y / 20Y / 30Y 收益率曲线、日变动 BP、2s10s 与中美利差；点击期限进入真实收益率日 K 详情 |
| A 股市场全景 | 行情中心 `/markets` 的 A 股页签内：指数涨跌、涨停板、资金详情、板块详情（默认品种为 000001 平安银行） |
| 详情页下钻 | 行情中心每张卡片可点击：`/detail/index/{code}`、`/detail/sector`、`/detail/stock/{symbol}`、`/detail/breadth`、`/detail/fund-flow` |
| 个股基本面 | 个股详情页展示公司简况（巨潮）、财务信息（同花顺按报告期）、资金流入流出（新浪成交分布：超大单/大单/中单/小单四档 + 近 3/5/10/20 日累计），不再单列历史数据表 |
| 指数成分股 | 指数详情页展示成分股与权重（科创50 等中证口径取官方权重，合计 100%），并给出每只成分股近 5 日 / 近 10 日涨跌幅，可按权重与区间涨跌幅排序、点击下钻到个股 |
| 自选模块 | 页面 `/watchlist`：按 A 股 / 期货 / 贵金属 / 美股 / 港股 / 外汇分类 |
| K 线图 | klinecharts v9：主附图指标、画线、周期/复权、图表类型与全屏切换；图表周期和画线保存在浏览器本地 |
| 实时行情 | 全站一条 WebSocket：自选 / 首页 / 详情页共享订阅集合，支持多市场动态订阅、心跳和指数退避重连 |
| 回测中心 | `/backtests` 回测列表（按标的 / 名称 / 市场 / 状态筛选）→ `/backtests/{run_id}` 回测报告：评测指标、收益曲线与回撤、标的 K 线买卖点、成交订单、回测日志；异步任务支持优先级、并发限制和取消 |
| 策略运行中心 | `/runtime`：回测发布到仿真、重启自动恢复、独立订单 / 头寸 / 权益账本、持仓损益分析；实盘交易暂未接入 |
| 策略工作目录 | 一个策略一个目录 `backend/data/strategies/<id>-<名称>/`（`strategy.py` / `versions` / `backtests` / `logs`）；策略面板左侧目录树 + 「打开目录」，可用 VS Code / Cursor / PyCharm / 资源管理器一键打开 |
| 设置页 | `/settings`：数据设置 / 大模型设置 / 同步设置分组 |
| 数据同步 | 启动即拉取 + 每 60 分钟同步；手动任务返回 `202 + job_id`，进度见 `GET /api/v1/sync/jobs/{job_id}`；`/api/v1/sync/events` 通过 SSE 广播数据集 revision 并驱动前端精准刷新 |

完整说明见 [docs/local-market-system.md](docs/local-market-system.md)。

## 设置与 AI 问答

- **设置**：界面左下角「设置」按钮（路由 `/settings`）可配置各数据源 API Key；
  大模型支持 OpenAI、DeepSeek、OpenCode Go、OpenRouter、通义千问、Kimi、GLM、
  硅基流动、Ollama 等预设和自定义 OpenAI 兼容 URL，另含行情模式与问答 Agent 行为开关。
  敏感项以 Fernet 加密落盘（`backend/data/settings.json`），接口只回显掩码，
  保存后自动清空行情缓存与适配器缓存并重建 Agent，**无需重启进程**。
- **AI 问答**：左侧菜单「AI 问答」（路由 `/qa`）用自然语言驱动内置
  **deepagents** 生成策略代码，自动完成契约校验、保存为策略、调用统一回测内核
  跑出指标与收益曲线，全程以 SSE 流式展示。未配置大模型时退化为内置模板，
  仍走同一条校验 + 回测 + 落库流程。每轮问答都会落库为历史会话
  （`qa_sessions` / `qa_turns`），左侧「历史会话」列表可随时点开继续追问、
  单条删除或整体清空；「新建会话」只开新话题，不会丢掉旧记录。

实现口径详见 [docs/agent-and-settings.md](docs/agent-and-settings.md)。

## 本地信号盒子

设置页「通知」分组里的**本地信号盒子**与企业微信同级：开启后，仿真与策略信号会用**同一条文案**
落库（表 `local_signal_messages`），可在设置页点「打开信号盒子」回看历史消息、未读标记与翻页。

页面每 5 秒轮询一次新消息；开启抽屉里的「桌面通知」并授权后，新消息会触发浏览器通知，
在 Windows 上即右下角的系统提示（需在 Windows「设置 → 通知」中允许浏览器）。多个标签页同时打开时，
只有 leader 标签页会弹系统通知，避免重复。

消息默认保留 30 天、最多 1000 条，可在设置里调整保留天数。

## 文档

- [docs/architecture.md](docs/architecture.md) —— 模块划分、数据流、扩展点
- [docs/framework-selection.md](docs/framework-selection.md) —— 回测/实盘框架选型对比与结论
- [docs/api.md](docs/api.md) —— REST 与 WebSocket 接口契约
- [docs/agent-and-settings.md](docs/agent-and-settings.md) —— 设置页配置项、安全存储与生效机制、AI 问答流程与回测衔接
- [docs/local-market-system.md](docs/local-market-system.md) —— 本地行情分析系统：启动配置、标的缓存、A 股市场全景、自选、K 线框架与数据同步
- [docs/mobile_push.md](docs/mobile_push.md) —— 把交易信号推送到手机：企业微信/钉钉/飞书/Server酱/PushPlus/Bark/ntfy/Telegram 对比与配置（`scripts/notify_signals.py`）

## 测试

```powershell
cd backend
uv run pytest -q
uv run ruff check .

cd ../frontend
npm run typecheck
```
