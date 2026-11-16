# 后端（FastAPI + uv）

```powershell
uv sync                    # 运行依赖
uv sync --extra dev        # + 测试/lint
uv sync --extra nautilus   # + NautilusTrader（可选）
uv sync --extra providers  # + ib_async（可选第三方行情源；akshare 已在内置依赖中）
uv run uvicorn app.main:app --reload --port 8081
uv run pytest -q
uv run ruff check .
```

策略源码统一采用 AKQuant `Strategy` 类格式。迁移基线与验证命令：

```powershell
uv run python scripts/verify_akquant_migration.py verify
uv run python scripts/verify_akquant_migration.py baseline  # 仅在明确需要重冻基线时使用
```

本地行情库与自检脚本：

```powershell
uv run python scripts/download_history.py --all-markets --bars 2000 --verify
uv run python scripts/check_live_markets.py     # 逐市场检查实时链路
# 研究策略注册（豆粕/白糖综合信号，写入本地行情库 + 策略库并跑平台回测；幂等）
uv run python scripts/register_meal_sugar_ensemble_strategies.py
```

环境变量（前缀 `QUANT_`）：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QUANT_DATA_MODE` | `live` | `live`（默认）/ `auto` / `sim` |
| `QUANT_DATABASE_URL` | `sqlite+aiosqlite:///./data/quant.db` | 数据库连接串 |
| `QUANT_BACKTEST_ENGINE` | `domestic` | `domestic` / `fast` / `nautilus` |
| `QUANT_BACKTEST_REQUIRE_REAL_DATA` | `true` | 正式回测拒绝模拟 / 降级行情 |
| `QUANT_SYNC_BLOCK_STARTUP` | `true` | 服务就绪前等待真实行情同步 |
| `QUANT_STARTUP_SYNC_REQUIRED` | `true` | A 股/期货无真实数据时拒绝就绪 |
| `QUANT_DEFAULT_INITIAL_CAPITAL` | `1000000` | 默认初始资金 |
| `QUANT_DEFAULT_COMMISSION_RATE` | `0.0003` | 默认手续费率 |
| `QUANT_DEFAULT_SLIPPAGE_BPS` | `1.0` | 默认滑点（基点） |
| `QUANT_DEBUG` | `false` | 调试日志 |
| `QUANT_STORE_ENABLED` | `true` | 启用本地行情库（Parquet） |
| `QUANT_STORE_DIR` | `backend/data/store` | 本地库目录 |
| `QUANT_STORE_WRITE_THROUGH` | `true` | 远程取数成功后写穿到本地库 |
| `QUANT_STORE_DAILY_STALENESS_DAYS` | `5` | 日线新鲜度窗口 |
| `QUANT_AKSHARE_ENABLED` | `true` | 启用内置 akshare 通道（免费、无需密钥） |
| `QUANT_AKSHARE_PREFER` | `auto` | akshare 站点偏好：`auto` / `em` / `sina` |
| `QUANT_AKSHARE_TIMEOUT` | `20` | 单次 akshare 取数超时（秒） |
| `QUANT_AKSHARE_SPOT_TTL` | `60` | 全市场快照缓存（秒） |
| `QUANT_OANDA_TOKEN` / `QUANT_OANDA_ACCOUNT_ID` | 空 | 启用 OANDA（外汇/贵金属） |
| `QUANT_POLYGON_API_KEY` | 空 | 启用 Polygon（美股） |
| `QUANT_IB_ENABLED` | `false` | 启用 Interactive Brokers |
| `QUANT_IB_HOST` / `QUANT_IB_PORT` | `127.0.0.1` / `7497` | TWS / IB Gateway 地址 |
