# 平台数据落盘地图（2026-12-03）

> 行情数据在 `backend/data/store/`；本文说明「除了行情数据以外」的管理数据落在哪里。
> 一句话：**一个 SQLite 主库 + 一组策略工作区文件镜像 + 设置/密钥 + 信号 outbox + 缓存/日志/备份**。

## 1. 总览

| 类别 | 位置 | 内容 | 是否可重建 |
| --- | --- | --- | --- |
| **主数据库** | `backend/data/quant.db`（+ `quant.db-wal` / `quant.db-shm`） | 策略、版本、回测、仿真账户/订单/持仓/信号/权益/日志、因子定义、自选、AI 问答、同步记录 | 否（管理数据唯一源） |
| **策略工作区** | `backend/data/strategies/<id>-<名称>/` | `strategy.py`、`meta.json`、`README.md`、`versions/vN.py/json`、`backtests/run-<id>.json`、`logs/run-<id>.log` | 可从 DB 代码/记录再生成，但人工编辑内容在这里 |
| **设置与密钥** | `backend/data/settings.json`、`backend/data/.settings.key` | 非敏感配置明文；LLM/飞书/企业微信/通知 API Token 等加密；Fernet 密钥单独存放 | 否（密钥丢失则密文不可解） |
| **静态配置** | `backend/config.yaml` | 端口、数据库连接、同步、回测默认参数等 | 可改，但属于部署配置 |
| **组合持仓** | `backend/data/portfolio_holdings.json` | 手工维护的持仓/观察标的（成本、数量、备注） | 否（人工数据） |
| **信号存档** | `backend/data/signal_outbox/sim-<id>/` | 每个交易日 `YYYY-MM-DD-morning.txt`、`-close.txt`（夜盘账户还有 night）与 `history.jsonl` | 否（推送审计记录） |
| **缓存** | `backend/data/cache/` | `symbols.parquet`、`ashare_overview.json`、`research_universe.json`、`strategy_reports.json` | 是（可重新拉取/生成） |
| **运行日志** | `backend/data/logs/app.log`（+ 轮转日志）、仓库根 `logs/backend.*.log`、`logs/frontend.*.log`、`logs/autostart.log` | 服务运行、调度、推送、错误日志；pid 文件也在 `logs/` | 是（但排障时需要） |
| **迁移备份** | `backend/data/backups/pre_akquant_20261110/` | AkQuant 迁移前的 `quant.db` + 整个 `strategies/` 快照 | 否（历史备份） |
| **测试数据库** | `backend/data/test_quant.db`（+ WAL/SHM） | pytest 使用的独立库，**不是生产管理数据** | 是（可删/重建） |
| **研究侧管理产物** | `research/live_hog/output/`、`research/live_hog/platform/` | 每日信号 JSON/CSV、日报、参数寻优结果、调参/回测报告、平台单文件策略、平台回测 JSON | 可由研究脚本重算 |
| **研究侧业务数据** | `research/live_hog/data/raw/` | LH0/连续合约、真实合约缓存、注册仓单 CSV | 部分需重新抓取 |

## 2. SQLite 主库表清单（17 张表）

数据库约 **18 MB + WAL 约 4.4 MB**（WAL 中可能还有最近提交、尚未 checkpoint 的数据）。

| 表 | 行数（参考） | 用途 |
| --- | ---: | --- |
| `strategies` | 35 | 策略主记录（名称、市场、标的、状态、最新版本、参数） |
| `strategy_versions` | 97 | 每个版本的代码快照 + 参数 |
| `backtest_runs` | 53 | 回测结果：参数、metrics、equity_curve、drawdown、trades、logs、code_snapshot（约 8.8 MB 文本） |
| `backtest_jobs` | 0 | 回测异步任务队列（当前为空） |
| `simulation_accounts` | 11 | 仿真账户：本金、权益、参数、execution 配置、信号推送状态、代码快照 |
| `simulation_positions` | 5 | 仿真当前持仓 |
| `simulation_orders` | 49 | 仿真订单流水 |
| `simulation_signals` | 141 | 仿真信号（slot=bar/morning/close/night） |
| `simulation_equity_points` | 2527 | 仿真权益曲线点 |
| `simulation_logs` | 4113 | 仿真运行/调仓/推送日志 |
| `signal_notification_states` | 0 | 通知 API 的按渠道投递去重状态（当前未使用） |
| `factors` | 6 | 因子定义（表达式、市场、标的、窗口、阈值），因子值按需计算不落库 |
| `watch_items` | 2 | 自选列表 |
| `qa_sessions` / `qa_turns` | 3 / 3 | AI 问答会话与轮次 |
| `sync_runs` | 385 | 行情同步任务记录（状态、耗时、错误） |
| `schema_migrations` | 3 | 数据库迁移版本 |

> `quant.db-wal` 与 `quant.db-shm` 是 SQLite WAL 模式的组成部分，**备份/迁移时必须一起处理**（见第 4 节）。

## 3. 以「生猪反转策略」为例

| 管理对象 | 位置 |
| --- | --- |
| 策略记录 | `quant.db` → `strategies` id=32 + `strategy_versions` v1 |
| 策略源码 | DB `strategy_versions.code` 与 `backend/data/strategies/32-生猪反转趋势策略 · LH-REVERSAL/strategy.py`、`versions/v1.py` |
| 元信息 / README | 同目录 `meta.json`、`README.md`、`backend/data/strategies/_index.json` |
| 平台回测 run 70 | `quant.db` → `backtest_runs` id=70；同时 `.../backtests/run-70.json`、`logs/run-70.log` |
| 仿真账户 #10 | `quant.db` → `simulation_accounts` id=10；持仓/订单/信号/权益/日志分别在 `simulation_positions/orders/signals/equity_points/logs` |
| 每日推送存档 | `backend/data/signal_outbox/sim-10/2026-12-03-morning.txt`、`2026-12-03-close.txt`、`history.jsonl`（11-26 起每个交易日的早盘/收盘记录） |
| 推送渠道配置 | `backend/data/settings.json`（`notify.enabled`、`notify.wecom.enabled`；webhook 在加密 secrets 中） |
| 研究侧报告/信号 | `research/live_hog/output/reports/`、`output/signals/`、`output/optimization/`、`platform/platform_backtest_reversal.json` |

## 4. 备份与恢复建议

### 4.1 一致性备份（服务运行中）

SQLite 不要直接复制 `quant.db`（WAL 中可能有数据）。推荐：

```powershell
cd D:\Code\quant-platform\backend
.venv\Scripts\python.exe -c "import sqlite3; s=sqlite3.connect('data/quant.db'); d=sqlite3.connect('data/backups/quant_20261203.db'); s.backup(d); d.close(); s.close()"
```

然后一并复制：

```text
backend/data/strategies/          # 策略工作区（代码/版本/回测 JSON/日志）
backend/data/settings.json        # 非敏感配置 + 加密 secrets
backend/data/.settings.key        # 解密 secrets 的 Fernet 密钥（必须一起备份）
backend/data/signal_outbox/       # 每日信号推送存档
backend/data/portfolio_holdings.json
backend/data/cache/               # 可选，可重建
backend/data/logs/                # 可选，排障用
backend/data/store/               # 行情数据，按需（约 75 MB）
```

> `settings.json` + `.settings.key` 等同于凭据，备份文件不要提交 Git、不要放到公开网盘。

### 4.2 停止服务后整体备份

```powershell
./scripts/serve.ps1 stop
# 复制 backend/data 整个目录（或除 store 外的管理数据子集）
./scripts/serve.ps1 start
```

### 4.3 重建/清理

- 管理数据重置：停服务 → 删除 `quant.db*`、`strategies/`、`signal_outbox/`、`cache/`，重启后自动重建空库；`store/` 保留则行情不丢。
- 只清理测试数据：删除 `backend/data/test_quant.db*` 即可。
- 迁移机器：`backend/data/` 整体拷贝（含 `.settings.key`），或按第 4.1 节选择性拷贝；注意路径变化对 `store/manifest.db` 无影响。

## 5. 注意

- **行情数据**（`backend/data/store/`、`store/manifest.db`）不属于本文范围；它是 Parquet + 元数据库，研究侧 `data/raw` 是另一套 CSV 缓存。
- **前端**只在浏览器 `localStorage` 保存导航展开、主题等 UI 状态，不是服务端管理数据。
- 管理数据存在 **DB 与工作区文件双写**：DB 是运行/查询的主源，工作区是可读/可编辑镜像；备份建议两边都保留。
- 当前平台服务地址：后端 `http://127.0.0.1:8081`，前端 `http://127.0.0.1:5175`，仿真账户 #10 页面 `/runtime/simulations/10`。
