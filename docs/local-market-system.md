# 本地行情分析系统说明

本文档对应「本地运行的行情分析系统」8 项要求的落地说明。

## 1. 启动与配置

```powershell
cd backend
uv run main.py          # 读取 config.yaml 后启动，默认 http://127.0.0.1:8081
```

- 入口：[backend/main.py](../backend/main.py)，打印生效配置后调用 uvicorn；
  原有 `uv run uvicorn app.main:app --reload` 方式同样可用。
- 统一配置：[backend/config.yaml](../backend/config.yaml)，键名与
  `app/core/config.py::Settings` 字段一一对应，共 68 项，覆盖服务、数据库、
  akshare 通道、标的缓存、定时同步、A 股市场全景、parquet 行情库、回测、
  第三方源、大模型、问答 Agent、安全存储。
- 优先级：函数入参 > 环境变量 `QUANT_*` > `config.yaml` > `.env` > 默认值；
  `config.yaml` 中写的相对路径统一相对 `backend/` 解析。
- 启动时会把未知配置项打印为告警，避免拼错键名后静默失效。
- 设置页面（`/settings`）保存的加密配置（`data/settings.json`）在运行时
  覆盖 `config.yaml`；即 config.yaml = 部署默认值，设置页 = 运行时覆盖。

## 2. 数据存储（parquet）

- 历史行情：`LocalDataStore`（`app/services/market/store.py`）按
  `market/symbol/period/adjust.parquet` 落盘，配 `manifest.json` 清单；
  `none / qfq / hfq` 三种复权口径独立保存，按时间去重合并并判定新鲜度。
- 旧版本没有复权字段的序列会迁移为 `unknown`，不会冒充 `none / qfq / hfq`；
  需要时从数据管理页重新下载目标复权口径。
- 标的字典：`data/cache/symbols.parquet`（见第 3 节）。
- 取数链路「本地库优先」，回测与图表优先读 parquet，保证结果可复现。

## 3. 标的信息缓存与搜索

- 服务：`app/services/market/symbols.py::symbol_cache`。
- 覆盖：A 股（`stock_info_a_code_name`，约 5500+ 只）、期货
  （`futures_display_main_sina`）、美股（`stock_us_spot_em`）、
  港股（`stock_hk_spot_em`），贵金属 / 外汇取内置目录。
  任上游失败自动回落到内置目录，缓存始终可用。
- 落盘与刷新：写入 parquet，超过 `symbols_refresh_hours`（默认 24h）
  自动重新拉取；也可在总览页「数据同步与标的字典」中手动刷新。
- 搜索：`GET /api/v1/markets/search?keyword=&market=&limit=`（等价接口
  `GET /api/v1/symbols/search`），支持代码 / 名称 / 行业的部分匹配，
  匹配度排序（完全相等 > 前缀 > 包含 > 名称 > 行业），命中即返回，毫秒级。
- 批量前缀命中：`limit` 上限放宽到 **1000**。本地字典 A 股 5566 条，其中
  `600` 开头 747 条，输入「600」可以一次拿全，不再被 20 条上限截断。
- 前端：「全站所有标的输入框」统一用 `frontend/src/components/SymbolSearch.vue`：
  `el-select-v2` 虚拟滚动 + 远程检索（220ms 防抖），下拉底部提示候选条数与
  「匹配过多，只显示前 N 条」；支持单选、多选（`multiple`，值用逗号分隔）与跨市场检索
  （不传 `market`）。已接入：行情中心、自选页、回测中心、AI 问答、
  策略管理「标的代码」、总览页「下载历史数据」（多选）。

## 4. A 股市场全景

- 入口：行情中心 `/markets` 选择 A 股页签后展示（旧链接 `/ashare` 会 302 到该页签）；
  组件：`frontend/src/components/AshareOverviewPanel.vue`。
- 接口：`GET /api/v1/ashare/overview`。
- 服务：`app/services/market/ashare.py`，每个区块独立取数、独立降级。

| 区块 | akshare 接口 | 降级 |
| --- | --- | --- |
| 沪深科创指数涨跌 | `stock_zh_index_spot_sina` | `stock_zh_index_spot_em` |
| 涨停 / 跌停股池 | `stock_zt_pool_em` / `stock_zt_pool_dtgc_em` | 自动回退到最近有数据的交易日 |
| 涨跌家数 / 活跃度 | `stock_market_activity_legu` | — |
| 大盘资金详情 | `stock_market_fund_flow`（东财，含一次重试） | 同花顺行业资金净额汇总 + 新浪指数收盘（明细分项置空） |
| 板块资金流 | `stock_sector_fund_flow_rank`（东财，含一次重试） | `stock_fund_flow_industry`（同花顺行业资金流） |
| 行业 / 概念板块 | `stock_sector_spot`（新浪） | `stock_board_*_name_em` |

- 覆盖指数：上证指数、深证成指、创业板指、科创 50、中小 100、北证 50。
- **A 股页签默认品种是 000001 平安银行**，贵州茅台（600519）不再出现在
  默认品种、默认自选列表与首屏 K 线里（仍可在搜索框里按代码 / 名称搜到）。
- 资金/板块区块会在响应里带上 `source` 字段（如「东方财富-大盘资金」「同花顺-行业资金流」），
  页面据此显示数据来源与降级提示；只有东财与同花顺都失败时才会报错。
- 任一区块失败会记录在响应的 `errors` 字段，前端以告警条列出，其余区块照常展示。

### 4.1 每张卡片都可下钻到详情页

行情中心 A 股页签上的所有卡片都是通往详情页的入口（悬停有高亮反馈，
卡片标题处也有「查看详情 / 全部」按钮）：

| 卡片 | 点击对象 | 详情页 | 后端接口 / 数据 |
| --- | --- | --- | --- |
| 指数卡片（6 个） | 卡片任意位置 | `/detail/index/{code}` | `GET /ashare/index/{code}`：快照 + 日线走势 + 历史数据表 |
| 涨跌与涨停统计 | 任一指标卡片 | `/detail/breadth` | `GET /ashare/breadth`：活跃度 + 涨停 / 跌停股池全量 |
| 资金详情 | 卡片标题「查看详情」/ 任一指标卡片 | `/detail/fund-flow` | `GET /ashare/fund-flow`：主力 / 超大 / 大 / 中 / 小单明细 + 历史序列 |
| 板块详情 | 表格任意行（资金流 / 行业 / 概念） | `/detail/sector?code=&name=` | `GET /ashare/sector`：板块概况 + 成分股（多数据源兜底） |
| 涨停股池 | 表格任意行或「全部」 | `/detail/stock/{symbol}`、`/detail/breadth?tab=limit_up` | `GET /markets/a_share/*`、`GET /ashare/breadth` |
| 市场情绪与资金面板 | 表格任意行 | `/detail/stock/{symbol}`、`/detail/sector?name=` | `GET /markets/{market}/sentiment` |
| 涨停 / 领涨榜、领跌榜 | 表格任意行 | `/detail/stock/{symbol}` | `GET /markets/{market}/sentiment` |

- 详情页头部统一有「返回」，直接打开链接（没有历史记录）时回到 `/markets`；
  左侧导航在详情页期间仍然高亮「行情中心」。
- 板块成分股、涨停 / 跌停股池里的个股行都能继续下钻到 `/detail/stock/{symbol}`，
  形成「大盘 → 板块 → 个股」三层联动。
- 板块详情按「新浪（`stock_sector_spot`）→ 同花顺（`stock_board_industry_name_ths` +
  行业概况 / 资金流）→ 东财（`stock_board_*_name_em`，单次探测 6s 超时）」的顺序定位板块，
  所以行情中心「板块资金流」页签里那些同花顺口径的板块名（如「半导体」）也能点进去。
- **成分股来源**（`_sector_members` 逐级降级，`backend/app/services/market/ashare.py`）：
  1. 新浪口径板块 → `stock_sector_detail`；
  2. 同花顺口径板块 → 板块详情页 + ajax 翻页（`q.10jqka.com.cn/thshy|gn/detail/code/{code}/`，
     需要 `ths.js` 现算的 `v` cookie，顺序翻页 + 空页退避重试），接口自带现价 / 涨跌幅 /
     成交额，口径与行情中心的板块资金流完全一致；匿名口径每页 20 条、最多 5 页（100 条），
     更深的页会跳登录；
  3. 被匿名上限截断（或同花顺整页没取到）时，用东财数据中心
     `datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_BOARD_CONSTITUENT`
     按板块名 / BK 代码取全量成分代码，再用新浪批量行情（`hq.sinajs.cn/list=`）补价后合并；
     该接口只在同花顺口径被截断时才用，避免两个口径的股票混进同一份列表；
  4. 东财 clist 直连：板块名 / 代码先回查 BK 代码（如「半导体」→ `BK1036`），
     再取成分股，主机按 `push2delay.eastmoney.com → push2.eastmoney.com` 顺序探测；
  5. akshare 的 `stock_board_*_cons_em` 封装；
  6. 仍然拿不到时，页面不再只说「未获取到」，而是把「试过哪些源、各自为什么失败」原样显示。

  实测（本机 push2 集群被断连的前提下）：半导体 188 只、化学制药 162 只、军工装备 82 只、
  中药 68 只、证券 50 只都能取到完整成分股，并带现价 / 涨跌幅 / 成交额。
  家数取「板块概况家数」与「成分股列表长度」的较大者，不会出现列表比家数还长的怪现象；
  只有同花顺被截断且东财也没有同名板块时，才会提示「本次只取到 N 只，列表可能不完整」。
- 「昨日涨停」这类只在东财有的板块（同花顺行业 / 概念、新浪行业里都没有同名板块）：
  板块定位的最后一步会去东财数据中心成分表按板块名回查 BK 代码（如 `BK0815`），
  概况留空、涨跌幅 / 涨跌家数 / 成交额由成分股现算，页面照样能下钻。
- A 股全景新增的三个详情接口都带 `settings.ashare_cache_ttl`（默认 60s）缓存，
  同一参数的并发请求会合并成一次上游取数。

### 4.2 市场情绪与资金（行情中心主体）

行情中心**不再展示单个标的的行情与历史数据概览**（K 线、盘口、历史数据表、自选列表），
这些内容只在品种详情页 `/detail/stock/{symbol}` 展示；行情中心改为以「市场」为观察对象：

- 组件：`frontend/src/components/MarketSentimentPanel.vue`（60s 自动刷新，可手动刷新）。
- 接口：`GET /api/v1/markets/{market}/sentiment?limit=`，服务
  `app/services/market/sentiment.py`。
- 展示内容：涨跌家数（上涨 / 下跌 / 平盘）、涨停 / 跌停家数、上涨占比、
  市场活跃度（仅 A 股）、平均涨跌幅（非 A 股）、涨跌分布条、成交额、主力净流入、
  领涨榜 / 领跌榜、板块资金榜（A 股，点击进入板块详情）。
- 口径（响应里的 `scope`，前端据此显示角标与提示）：
  `market` = 全市场口径；`sample` = 本地字典主力品种采样；`unavailable` = 本次无数据。
  A 股直接复用「A 股市场全景」的交易所统计（全市场涨跌家数、两市成交额、
  东财 / 同花顺主力资金与板块资金），期货 / 贵金属 / 外汇用采样口径并明确提示。
- 取数兜底（`backend/app/services/market/ashare.py`）：东财 push2 集群在本机 / 部分机房
  会被直接断连（`RemoteDisconnected`），所以主力资金与涨跌家数都有镜像兜底 ——
  - 涨跌家数：乐咕活跃度（`stock_market_activity_legu`）优先，失败时用东财
    `ulist.np` 的沪深两市 `f104 / f105 / f106` 相加（上涨 / 下跌 / 平盘），
    避免整片显示 0；
  - 板块资金流：akshare 的东财封装 → clist 镜像（`push2delay`）→ 同花顺行业资金流，
    镜像口径只有净额没有流入 / 流出总额，所以板块成交额直接取 `f6`。
- 行情中心的标的搜索框只负责「选标的 → 跳到详情页」，点击刷新会重建整个面板
  与 A 股全景区块。

## 5. 自选模块

- 入口：左侧菜单「自选」（`/watchlist`）。
- 数据：`watch_items` 表，按市场分类，固定展示顺序为
  A 股 / 期货 / 贵金属 / 美股 / 港股 / 外汇。
- 接口：`GET /watchlist`（分组）、`GET /watchlist/quotes`（批量行情，15s 轮询）、
  `POST /watchlist`、`DELETE /watchlist/{market}/{symbol}`。
- 交互：任意行情页可「加入自选」；自选页点击行跳转到行情中心。

## 6. K 线图框架

- 组件：`frontend/src/components/KLineChart.vue`，基于 **klinecharts v9**
  （TradingView 类交互：滚轮缩放、拖拽平移、十字光标、副图联动）。
- 主图指标：MA / EMA / BOLL / SAR；附图指标：VOL / MACD / KDJ / RSI / CCI / WR，
  可自由增减。
- 画线工具：线段、射线、水平线、垂直线、价格线、斐波那契、矩形，支持一键清除。
- 涨跌配色遵循 A 股习惯（红涨绿跌），深浅主题随全局主题切换。
- 买卖点标注：组件支持 `markers` 属性（`{time, price, side, text}`），
  用自定义叠加层 `qpTradeMarker` 画成「买（红，标注在价格下方、箭头指向 K 线）/
  卖（绿，标注在价格上方、箭头指向 K 线）」，工具栏可一键显隐；
  时间对不上的标记会被自动跳过，不会出现飘在外面的箭头。

## 6.1 回测中心与回测报告

- **回测列表** `/backtests`：筛选条支持「标的代码 / 名称」模糊搜索（输入 `600`
  即列出 600 开头的标的，走后端 `GET /backtests?keyword=`）、市场与状态筛选，
  表格展示总收益 / 夏普 / 最大回撤 / 成交笔数 / 耗时，右下角分页；
  右上角「新建回测」以抽屉形式复用 `BacktestForm`（参数与旧版一致），
  从策略管理 / 策略面板 / AI 问答带 `?strategy_id=` 进来时会自动过滤并预填该策略。
- **回测报告** `/backtests/{run_id}`：点击列表任意一行（或行内「报告」）进入，
  依次展示
  1. 评测指标：总损益、总收益、年化、基准 / 超额、夏普、索提诺、卡玛、
     最大回撤与回撤持续、波动、胜率、盈亏比、成交笔数、平均持仓、换手、手续费、期末权益；
  2. 收益曲线与回撤（`EquityCurveChart`，净值 / 基准 / 回撤三线双图）；
  3. 标的 K 线与买卖点：按回测的 `market / symbol / period` 取 K 线
     （A 股 / 美股 / 港股用前复权，与回测取数口径一致），
     把每笔成交拆成「开仓 + 平仓」两个买卖点标注在 K 线上，
     区间外的点位自动隐藏并在卡片上说明数量；
  4. 成交订单列表：开平时间、方向、开平价格、数量、盈亏、收益率、手续费、
     持仓根数、平仓原因、成交额；
  5. 回测日志：`RunMonitor` 原样展示内核日志（行情源、引擎回退、策略输出）。
  头部「重新回测」按原策略 + 原标的 + 原参数预填表单，一键复跑。

## 6.2 策略工作目录（一个策略一个目录）

- **落盘位置**：`backend/data/strategies/<id>-<策略名>/`，目录名取「策略 ID + 清洗后的
  策略名」（保留中文，去掉 `<>:"/\|?*` 等非法字符，最多 40 字符），改名不会漂移；
  `data/strategies/_index.json` 维护 `id → 目录名` 映射，删除策略时目录挪到 `_trash/` 可恢复。
- **目录布局**：

  | 路径 | 内容 | 可写 |
  | --- | --- | --- |
  | `strategy.py` | 当前生效代码，保存即生成新版本 | ✅ 面板内可改 |
  | `meta.json` | 元信息 / 参数 / 版本索引 | 只读 |
  | `README.md` | 目录说明与约定 | 只读 |
  | `versions/vN.py` / `vN.json` | 历史版本代码 / 参数与备注 | 只读 |
  | `backtests/run-N.json` | 每次回测的完整产物 | 只读 |
  | `logs/run-N.log` | 每次回测的内核日志 | 只读 |
  | `logs/debug.log` | 面板「运行调试」的追加日志 | 只读 |

  写入是幂等的：内容没变不重复写盘，服务启动时按库里已有策略补齐目录（`lifespan`）。
- **策略面板左侧目录树**（`frontend/src/components/StrategyExplorer.vue`）：
  点文件名即在右侧打开——`strategy.py` 进主编辑器（可改可保存），
  `versions/*` `backtests/*` `logs/*` 只读预览；卡片头会标注「只读预览（目录里的快照文件）」，
  右上角「回到 strategy.py」一键切回。
- **「打开目录」按钮**：默认编辑器由设置项 `strategy.editor` 决定，
  下拉可临时切换。探测顺序 **VS Code → Cursor → PyCharm → 资源管理器**
  （`auto` 取第一个可用项），Windows 上 `.cmd/.bat` 经 `cmd.exe /c` 启动；
  探测时会显式把 `%WINDIR%\System32`、`%LOCALAPPDATA%\Programs` 等系统目录补进
  `PATH`，避免服务从受限环境启动时把「资源管理器」误判成未安装。
  装了别的编辑器（Trae、Windsurf、Sublime…）时，用设置项
  `strategy.editor_command` 填任意命令即可，如 `windsurf {path}`。
- **安全边界**：所有文件接口只接受目录内相对路径，
  `..` / 绝对路径 / 盘符一律拒绝；只有 `strategy.py` 可写，其余文件直接 400。

## 7. 设置页面

`/settings` 按类型分组渲染，字段定义在
`backend/app/services/appconfig/schema.py`：

| 分组 | 内容 |
| --- | --- |
| 数据设置 · 数据源 | akshare 通道（启用 / 站点偏好 / 超时 / 快照缓存）、OANDA、Polygon、IB |
| 数据设置 · 行情与本地库 | 行情模式、本地库开关、写穿、标的字典刷新周期、A 股市场全景缓存 |
| 数据设置 · 自动同步 | 启动同步、同步间隔、同步内容、回补 K 线数、并发 |
| 策略工作目录 | 目录位置（默认 `data/strategies`）、默认编辑器（`auto` / vscode / cursor / pycharm / explorer / none）、自定义编辑器命令 |
| 大模型设置 | 主流提供商预设、自定义 Base URL、API Key、模型名、采样温度、最大 Token、超时 |
| 问答与回测 | Agent 开关、自动回测、自动保存策略、默认 K 线数、最大步数 |

敏感项加密落盘、接口只回显掩码，保存后清空缓存并重建适配器 / Agent，无需重启。

## 8. 数据同步

- 服务：`app/services/sync/service.py::sync_service`，在 FastAPI lifespan 中启动。
- 默认在服务就绪前阻塞拉取一次真实行情（`sync_block_startup`），A 股与期货
  默认品种始终刷新，额外研究序列仅在过期时补拉；随后每 `sync_interval_minutes`
  （默认 60）分钟同步一次，可在设置页调整。
- 调度按「单调时钟截止时间」排期，并每 `CONFIG_POLL_SECONDS`（30s）回看一次
  `settings`：在设置页改完同步间隔（或把间隔从 0 重新打开）后**无需重启**，最多
  30 秒就按新间隔重新排期；等待步长取「30s 与距下次同步剩余时间」中较小者，
  所以到点的那次同步不会被轮询拖后；关闭定时同步时后台任务仍在，只轮询配置。
- 调度日志会打印「数据同步：N 分钟后进行下一次同步」，配合
  `GET /api/v1/sync/status` 返回的 `next_run_at` 可直接核对下一次同步时间。
- 同步内容：
  1. 标的字典 → `data/cache/symbols.parquet`（超过刷新周期才拉）；
  2. 六大市场默认品种日线 → 本地 parquet 行情库（按复权口径增量抓取并合并）；
     从本地最后一条 K 线回看 3 天作为水位；首次下载默认从 `1990-01-01`
     请求，数据源会按实际上市日返回，内部安全上限为 20,000 根；
     `qfq / hfq` 每 `sync_full_refresh_days`（默认 7）天全量校准一次；股票默认
     `qfq`，期货 / 贵金属 / 外汇默认 `none`。
- 历史起点可在设置页配置为具体日期；留空等价于「上市以来 / 数据源最早数据」。
  手动下载对话框可单独覆盖全局起点，已有本地序列的日常同步仍从本地水位增量拉取。
- 特性：正式模式启动同步阻塞到数据可用、同步后清空行情 TTL 缓存并重建适配器、
  同一时刻只跑一次、`data_mode=sim` 时不访问上游；正式回测另有真实来源校验；
  同步任务元信息、阶段、进度、失败数与最终摘要持久化到 `sync_runs` 表。
- 手动触发：`POST /api/v1/sync/run` 立即返回 `202` 与 `job_id`，通过
  `GET /api/v1/sync/jobs/{job_id}` 查询进度，`GET /api/v1/sync/jobs` 查看最近任务；
  总览页「数据同步与标的字典」面板会显示阶段和进度条。
- 序列内容变化时递增本地 `revision` 并通过 `GET /api/v1/sync/events`（SSE）
  广播 `dataset.changed`。同步只清除对应数据集标签的缓存，不再整体清空行情缓存；
  详情页收到匹配事件后自动刷新 K 线。

## 9. 加载性能

行情中心的「A 股全景 + 市场情绪」是全站最重的两条链路，优化点：

- **前端共享刷新调度**：`utils/refreshScheduler.ts` 按资源 key 统一管理市场情绪、
  A 股全景和自选报价。同一资源只保留一个定时器与一个在途请求；页面隐藏时暂停，
  恢复可见或网络重连后只补刷已到期任务，并用少量随机抖动错开请求。

- **取数并发**：`app/services/market/base.py::data_executor` 用
  `akshare_workers`（默认 6）个线程跑同步 akshare 调用。py_mini_racer(V8) 的
  *并发初始化* 会直接 abort 进程，所以线程池创建前先在单线程里 `prime_v8()`
  预热一次；实测预热后再并发建上下文是安全的。原来单线程排队会让
  `asyncio.gather` 的八个区块退化成串行。
- **一份数据只算一次**：A 股全景的缓存键不再包含分页参数，行情中心（80/40）与
  情绪面板（20/40）共用同一份快照再按需切片；各市场情绪也改为按市场缓存、
  按 limit 切片。
- **过期先给旧值**：`app/core/cache.py::TTLCache` 支持
  `stale_ttl`（配置项 `ashare_stale_ttl`，默认 1800s）。缓存过了
  `ashare_cache_ttl`（默认 120s）但仍在 stale 窗口内时，请求立刻拿到旧值，
  同时后台单飞刷新，浏览器不会再对着转圈等取数。
- **启动预热**：`app/services/market/prewarm.py` 在服务起来后（`prewarm_delay_seconds`
  后）后台预热 A 股全景与六大市场情绪，预热耗时只记日志、不阻塞启动。
- **落盘上一份快照**：每次算完把 A 股全景与各市场情绪写入
  `data/cache/ashare_overview.json`、`data/cache/sentiment/*.json`
  （`snapshot_persist_enabled`），启动时由 `persist.seed_cache()` 塞回内存缓存
  并标记为「已过期」。这样即使预热还没跑完，首个请求也能立刻返回上一份数据
  （页面上的「数据时间」标签如实显示 `as_of`），后台再刷新；
  `snapshot_persist_max_age_hours`（默认 72）之外的文件会被忽略。

实测（本机，冷启动后清空内存缓存）：A 股全景取数 13.3s → 5.6~6.4s；
`markets/a_share/sentiment` 从独立的 15.4s 取数变成复用同一份缓存（≈0s）；
外汇情绪 5.9s → 1.3s。走缓存后页面上的所有行情请求都在 10ms 量级。

前端配合：`MarketSentimentPanel` / `AshareOverviewPanel` / 总览页只在「还没有
任何数据」时才盖遮罩，刷新时只在按钮上转圈并显示「后台刷新中」，失败时给出
可重试的错误提示，不再整片转圈。

## 已知环境限制

`push2.eastmoney.com` 在部分网络（含本机）会被拒绝连接，因此依赖该域名的
接口（板块资金流、美股 / 港股全量列表、东财指数）会自动降级或回落到内置目录，
页面以告警条提示缺失区块；`push2ex.eastmoney.com`（涨停股池）与新浪接口正常。

`stock_market_activity_legu`（乐咕乐股-市场活跃度）目前会先挂十几秒再报
`No tables found`，因此「上涨 / 下跌 / 平盘家数、市场活跃度」这几个字段可能为空，
页面会以「部分区块本次未取到数据」提示；该区块刻意不加失败重试（重试只会让整份
快照多等一倍）。新浪全市场快照 `stock_zh_a_spot` 可作为兜底数据源，但一次要
17 秒左右，不适合放在首屏链路上。指数接口（新浪 / 东财）偶发返回 HTML 或断连，
已加重试与多候选择一，稳定性明显好于之前。
