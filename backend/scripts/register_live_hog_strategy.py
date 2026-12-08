"""注册生猪（LH）多模型策略，写入平台行情库并跑最近两年平台回测。

用法（backend 目录）::

    .venv\\Scripts\\python.exe scripts/register_live_hog_strategy.py
    .venv\\Scripts\\python.exe scripts/register_live_hog_strategy.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd  # noqa: E402
from sqlalchemy import select  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.db.models import StrategyVersion  # noqa: E402
from app.db.session import SessionFactory  # noqa: E402
from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.backtest.runner import BacktestSpec, execute  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

NAME = "生猪多模型综合信号 · LH-ENSEMBLE"
SYMBOL = "LH0"
MARKET = MarketKey.FUTURES
PERIOD = Period.D1
# 平台回测需要 200 日均线预热，因此从 2023 年开始加载；报告同时给出最近两年子区间。
START = "2023-01-03"
END = "2026-11-19"
REPORT_START = "2024-11-19"
INITIAL_CAPITAL = 250_000.0
# 仅作为平台下单的保证金预算上限：1 手在 3 万元/吨时约需 5.8 万保证金，
# 0.30 × 25 万 = 7.5 万，保证全区间都能开出 1 手；实际手数由策略 lots=1 固定。
POSITION_PCT = 0.30
MULTIPLIER = 16.0
TICK_SIZE = 5.0
MARGIN_RATE = 0.12
COMMISSION_PER_LOT = 15.0
SLIPPAGE_BPS = 5.0
CODE_PATH = REPO / "research/live_hog/platform/strategy_live_hog_ensemble.py"
CSV_PATH = REPO / "research/live_hog/data/raw/LH_continuous.csv"
OUT = REPO / "research/live_hog/platform/platform_backtest.json"


def read_frame(start: str, end: str) -> pd.DataFrame:
    frame = pd.read_csv(CSV_PATH)
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    frame = frame[(frame["date"] >= start) & (frame["date"] <= end)].reset_index(drop=True)
    if frame.empty:
        raise RuntimeError(f"研究 CSV 无数据：{CSV_PATH}")
    return frame


def write_store(frame: pd.DataFrame) -> dict[str, Any]:
    store = get_store()
    path = store.path_for(MARKET, SYMBOL, PERIOD, "none")
    before = len(pd.read_parquet(path)) if path.exists() else 0
    bars = [
        KlineBar(
            time=f"{row.date}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume or 0.0),
            amount=float(row.volume or 0.0) * MULTIPLIER * float(row.close),
            open_interest=float(row.hold or 0.0),
        )
        for row in frame.itertuples(index=False)
    ]
    info = store.write(
        MARKET,
        SYMBOL,
        PERIOD,
        bars,
        "research:live_hog/LH_continuous(ratio back-adjusted; akshare:sina:futures_zh_daily_sina contracts)",
        "none",
    )
    written = store.read(MARKET, SYMBOL, PERIOD, "none")
    if not written:
        raise RuntimeError("写入后本地库读不到 LH0")
    wf = pd.DataFrame([bar.model_dump() for bar in written])
    wf["date"] = wf["time"].str[:10]
    merged = wf.merge(frame, on="date", how="inner", suffixes=("_store", "_csv"))
    if len(merged) != len(frame):
        raise RuntimeError(f"LH0 本地库与 CSV 日期不齐：{len(merged)} vs {len(frame)}")
    for column in ("open", "high", "low", "close"):
        gap = float((merged[f"{column}_store"] - merged[f"{column}_csv"]).abs().max())
        if gap > 1e-9:
            raise RuntimeError(f"LH0 本地库 {column} 与 CSV 不一致：{gap}")
    return {
        "path": str(path),
        "rows_before": before,
        "rows_after": info.rows,
        "start": str(written[0].time),
        "end": str(written[-1].time),
        "source": info.source,
    }


async def ensure_strategy(code: str) -> tuple[Any, dict[str, Any]]:
    namespace = strategy_runtime.load(code)
    params = strategy_runtime.default_params(namespace.param_specs)
    if not params:
        raise RuntimeError("没有解析出策略参数")
    async with SessionFactory() as session:
        existing = await manager.get_strategy_by_name(session, NAME)
        if existing is None:
            strategy = await manager.create_strategy(
                session,
                StrategyCreate(
                    name=NAME,
                    description=(
                        "生猪（LH）期货多模型综合信号：趋势/波段/动量/震荡四模型加权投票，"
                        "ADX/ER 识别行情状态，EMA200 做多空方向过滤；固定手数、多空双向。"
                        "源码来自 research/live_hog，回测区间 2024-11-19 ~ 2026-11-19。"
                    ),
                    market=MARKET,
                    symbol=SYMBOL,
                    period=PERIOD,
                    tags=["期货", "生猪", "多模型", "综合信号"],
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
                    StrategyVersionCreate(code=code, params=params, note="同步生猪多模型策略"),
                )
                action = "version_added"
            else:
                action = "reused"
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
            "params": dict(strategy.params),
            "workspace_dir": str(root),
        }


def subset_metrics(result: Any, start: str, end: str) -> dict[str, Any]:
    curve = pd.DataFrame([point.model_dump() for point in result.equity_curve])
    if curve.empty:
        return {}
    curve["date"] = curve["time"].str[:10]
    sub = curve[(curve["date"] >= start) & (curve["date"] <= end)].reset_index(drop=True)
    if len(sub) < 2:
        return {}
    eq = sub["equity"].to_numpy(float)
    total = float(eq[-1] / eq[0] - 1.0)
    dd = float((eq / pd.Series(eq).cummax().to_numpy() - 1.0).min())
    return {
        "start": sub["date"].iloc[0],
        "end": sub["date"].iloc[-1],
        "total_return": round(total, 4),
        "max_drawdown": round(dd, 4),
        "final_equity": round(float(eq[-1]), 2),
        "bars": int(len(sub)),
    }


async def main(dry_run: bool, start: str, end: str) -> None:
    frame = read_frame(start, end)
    store_info = None if dry_run else write_store(frame)
    code = CODE_PATH.read_text(encoding="utf-8")
    strategy, info = await ensure_strategy(code)
    print(f"strategy id={info['strategy_id']} action={info['action']} v{info['latest_version']}")

    spec = BacktestSpec(
        code=code,
        market=MARKET,
        symbol=SYMBOL,
        period=PERIOD,
        params={},
        strategy_id=strategy.id,
        bars=5000,
        start=start,
        end=end,
        adjust="none",
        name=NAME,
        initial_capital=INITIAL_CAPITAL,
        commission_rate=0.0,
        min_commission=0.0,
        slippage_bps=SLIPPAGE_BPS,
        stamp_duty=0.0,
        position_pct=POSITION_PCT,
        allow_short=True,
        contract_multiplier=MULTIPLIER,
        margin_rate=MARGIN_RATE,
        lot_size=1,
        tick_size=TICK_SIZE,
        t_plus_one=False,
        enforce_price_limit=False,
        commission_per_lot=COMMISSION_PER_LOT,
        close_today_commission_rate=0.0,
        engine="domestic",
        persist=not dry_run,
    )
    async with SessionFactory() as session:
        result = await execute(session, spec)
    m = result.metrics.model_dump()
    platform = {
        "run_id": result.run_id,
        "engine": result.engine,
        "status": result.status,
        "annual_return": m.get("annual_return"),
        "max_drawdown": m.get("max_drawdown"),
        "sharpe_ratio": m.get("sharpe_ratio"),
        "total_return": m.get("total_return"),
        "final_equity": m.get("final_equity"),
        "trade_count": m.get("trade_count"),
        "win_rate": m.get("win_rate"),
        "profit_factor": m.get("profit_factor"),
        "bars": len(result.equity_curve),
        "trades": len(result.trades),
        "error": result.error,
    }
    two_year = subset_metrics(result, REPORT_START, end)
    research_metrics_path = REPO / "research" / "live_hog" / "output" / "backtest_final_250k" / "metrics.json"
    research_metrics = (
        json.loads(research_metrics_path.read_text(encoding="utf-8"))
        if research_metrics_path.exists()
        else {}
    )
    print("platform full:", json.dumps(platform, ensure_ascii=False))
    print("platform 2y:", json.dumps(two_year, ensure_ascii=False))

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "strategy": {"name": NAME, "id": info["strategy_id"], **info},
        "research": {
            "code": str(CODE_PATH.relative_to(REPO)).replace("\\", "/"),
            "csv": str(CSV_PATH.relative_to(REPO)).replace("\\", "/"),
            "start": REPORT_START,
            "end": end,
            "capital": INITIAL_CAPITAL,
            "lots": 1,
            "metrics": research_metrics,
        },
        "platform": {
            "full": platform,
            "two_year": two_year,
        },
        "store": store_info,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"output: {OUT}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    args = parser.parse_args()
    asyncio.run(main(args.dry_run, args.start, args.end))
