"""把「红利低波ETF 底仓+回撤加仓（DIV-CORE）」注册进平台并跑通平台回测。

口径
----
- 策略源码：``research/dividend_lowvol/strategy.py``（70% / 95% 两档分数仓位）；
- 行情：``research/dividend_lowvol/data/512890_qfq.csv``（512890 前复权日线，
  2021-10-25 份额折算已用 515180 代理校准），把 2019-01-18 ~ 2026-11-06 写入
  ``backend/data/store/a_share/512890/1d.parquet``；
- 回测：平台 ``runner.execute`` + ``BacktestSpec(engine="fast")``。策略是 70%/95%
  两档仓位，DomesticEventEngine 只支持 0/1，因此必须用 FastVectorEngine。

用法（在 backend 目录下）::

    .venv\\Scripts\\python.exe scripts/register_dividend_strategy.py
    .venv\\Scripts\\python.exe scripts/register_dividend_strategy.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, ".")

import pandas as pd  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db.models import Strategy, StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.backtest.runner import BacktestSpec, execute  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
RESEARCH = REPO / "research" / "dividend_lowvol"
CSV_PATH = RESEARCH / "data" / "512890_qfq.csv"
CODE_PATH = RESEARCH / "strategy.py"
OUTPUT_DIR = RESEARCH / "platform"
OUTPUT_PATH = OUTPUT_DIR / "platform_backtest.json"

START = "2021-11-08"
END = "2026-11-06"
SYMBOL = "512890"
STRATEGY_NAME = "红利低波ETF 底仓+回撤加仓 · DIV-CORE"
STRATEGY_DESCRIPTION = (
    "红利低波ETF（512890）持仓策略：常态 70% 底仓长期持有，收盘价较 252 日高点回撤 ≥8% 时加仓至 95%，"
    "回撤修复后回到 70%；不做趋势择时。信号 t 根收盘生成、t+1 根开盘成交（平台 fast 引擎按收盘对收盘近似）。"
    "源码来自 research/dividend_lowvol/strategy.py，回测区间 2021-11-08 ~ 2026-11-06。"
)
STRATEGY_TAGS = ["持仓", "红利低波", "回撤加仓"]
STORE_SOURCE = "research:dividend_lowvol/512890_qfq(akshare:sina:fund_etf_hist_sina:qfq+split-spliced)"


def read_research_csv() -> pd.DataFrame:
    frame = pd.read_csv(CSV_PATH, parse_dates=["date"])
    frame = frame[(frame["date"] >= "2019-01-18") & (frame["date"] <= END)].reset_index(drop=True)
    if frame.empty:
        raise RuntimeError(f"研究 CSV 没有数据：{CSV_PATH}")
    return frame


def write_store(frame: pd.DataFrame) -> dict[str, Any]:
    store = get_store()
    path = store.path_for(MarketKey.A_SHARE, SYMBOL, Period.D1)
    before = len(pd.read_parquet(path)) if path.exists() else 0
    bars = [
        KlineBar(
            time=f"{row.date.date()}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume),
            amount=float(row.amount),
            open_interest=0.0,
        )
        for row in frame.itertuples(index=False)
    ]
    info = store.write(MarketKey.A_SHARE, SYMBOL, Period.D1, bars, STORE_SOURCE)
    written = store.read(MarketKey.A_SHARE, SYMBOL, Period.D1)
    written_frame = pd.DataFrame([bar.model_dump() for bar in written])
    written_frame["date"] = pd.to_datetime(written_frame["time"].str[:10])
    merged = written_frame.merge(frame, on="date", how="inner", suffixes=("_store", "_csv"))
    gap = float((merged["close_store"] - merged["close_csv"]).abs().max())
    return {
        "path": str(path),
        "rows_before": before,
        "rows_after": info.rows,
        "range_start": str(written[0].time),
        "range_end": str(written[-1].time),
        "csv_rows": len(frame),
        "overlap_rows": len(merged),
        "max_abs_close_diff": gap,
        "source": info.source,
    }


async def ensure_strategy(session) -> tuple[Strategy, dict[str, Any]]:  # noqa: ANN001
    code = CODE_PATH.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    params = strategy_runtime.default_params(namespace.param_specs)
    existing = await manager.get_strategy_by_name(session, STRATEGY_NAME)
    action = "reused"
    if existing is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=STRATEGY_NAME,
                description=STRATEGY_DESCRIPTION,
                market=MarketKey.A_SHARE,
                symbol=SYMBOL,
                period=Period.D1,
                tags=STRATEGY_TAGS,
                params=params,
                code=code,
            ),
        )
        action = "created"
    else:
        strategy = existing
        latest = max(strategy.versions, key=lambda item: item.version_no) if strategy.versions else None
        if latest is None or latest.code != code:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(code=code, params=params, note="同步 research/dividend_lowvol/strategy.py"),
            )
            action = "version_added"
        await session.refresh(strategy)

    strategy = await manager.get_strategy(session, strategy.id)
    version_rows = list(
        (await session.execute(select(StrategyVersion).where(StrategyVersion.strategy_id == strategy.id)))
        .scalars()
        .all()
    )
    snapshot = workspace.snapshot(strategy, code=code, versions=version_rows)
    root = await asyncio.to_thread(workspace.sync_versions, snapshot)
    return strategy, {
        "action": action,
        "strategy_id": strategy.id,
        "latest_version": strategy.latest_version,
        "params": dict(strategy.params or {}),
        "workspace_dir": str(root),
        "workspace_files": sorted(str(item.relative_to(root)).replace("\\", "/") for item in root.rglob("*") if item.is_file()),
    }


async def run_backtest(session, strategy_id: int, code: str, dry_run: bool) -> dict[str, Any]:  # noqa: ANN001
    spec = BacktestSpec(
        code=code,
        market=MarketKey.A_SHARE,
        symbol=SYMBOL,
        period=Period.D1,
        params={},
        strategy_id=strategy_id,
        bars=3000,
        start=START,
        end=END,
        adjust="qfq",
        name=STRATEGY_NAME,
        initial_capital=1_000_000.0,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_bps=1.0,
        stamp_duty=0.0,
        position_pct=1.0,
        allow_short=False,
        engine="fast",
        persist=not dry_run,
    )
    result = await execute(session, spec)
    metrics = result.metrics.model_dump()
    baseline = json.loads((RESEARCH / "results" / "results.json").read_text(encoding="utf-8"))
    base = next(item for item in baseline["variant_table"] if item["name"] == "底仓70%+回撤8%加满")
    bar_log = next((line for line in result.logs if line.startswith("行情源：")), "")
    return {
        "run_id": result.run_id,
        "strategy_id": strategy_id,
        "status": result.status,
        "engine": result.engine,
        "spec": {
            "symbol": SYMBOL,
            "period": spec.period.value,
            "start": spec.start,
            "end": spec.end,
            "bars": spec.bars,
            "engine": spec.engine,
            "initial_capital": spec.initial_capital,
            "commission_rate": spec.commission_rate,
            "slippage_bps": spec.slippage_bps,
            "stamp_duty": spec.stamp_duty,
        },
        "data_source_log": bar_log,
        "bars": len(result.equity_curve),
        "first_bar": result.equity_curve[0].time if result.equity_curve else "",
        "last_bar": result.equity_curve[-1].time if result.equity_curve else "",
        "metrics": metrics,
        "research_metrics": {k: base[k] for k in ("annual_return", "max_drawdown", "sharpe", "calmar", "trades", "avg_weight")},
        "deviation": {
            "annual_diff_pp": round((metrics["annual_return"] - base["annual_return"]) * 100, 3),
            "mdd_diff_pp": round((metrics["max_drawdown"] - base["max_drawdown"]) * 100, 3),
            "sharpe_diff": round(metrics["sharpe_ratio"] - base["sharpe"], 3),
            "note": "平台 fast 引擎为收盘对收盘、逐日再平衡；研究为月度检查、t+1 开盘成交，差异属口径不同。",
        },
        "logs": result.logs,
        "trades": [trade.model_dump() for trade in result.trades][:10],
        "error": result.error,
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="不落库、不写工作目录")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    frame = read_research_csv()
    store_info = write_store(frame)

    await init_db()
    async with SessionFactory() as session:
        strategy, strategy_info = await ensure_strategy(session)
        code = CODE_PATH.read_text(encoding="utf-8")
        backtest = await run_backtest(session, strategy.id, code, args.dry_run)

    payload = {
        "strategy": STRATEGY_NAME,
        "strategy_id": strategy.id,
        "registered_at": pd.Timestamp.now().isoformat(timespec="seconds"),
        "store": store_info,
        "workspace": strategy_info,
        "backtest": backtest,
    }
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"行情库：{store_info['rows_after']} 根（{store_info['range_start']} ~ {store_info['range_end']}），"
          f"与 CSV 最大偏差 {store_info['max_abs_close_diff']:.2e}")
    print(f"策略：id={strategy.id}，{strategy_info['action']}，版本 v{strategy_info['latest_version']}，"
          f"工作目录 {strategy_info['workspace_dir']}")
    print(f"平台回测：run_id={backtest['run_id']} engine={backtest['engine']}，"
          f"年化 {backtest['metrics']['annual_return']:+.2%}，回撤 {backtest['metrics']['max_drawdown']:.2%}，"
          f"Sharpe {backtest['metrics']['sharpe_ratio']:.2f}，交易 {backtest['metrics']['trade_count']} 笔")
    print(f"研究口径：年化 {backtest['research_metrics']['annual_return']:+.2%}，"
          f"回撤 {backtest['research_metrics']['max_drawdown']:.2%}，Sharpe {backtest['research_metrics']['sharpe']:.2f}")
    print(f"偏差：年化 {backtest['deviation']['annual_diff_pp']:+.2f}pp，回撤 {backtest['deviation']['mdd_diff_pp']:+.2f}pp")
    print(f"产物：{OUTPUT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())
