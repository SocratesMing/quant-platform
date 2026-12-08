"""把生猪反转趋势策略注册进平台、跑平台回测，并发布为每日仿真账户。

用法（backend 目录）::

    .venv\\Scripts\\python.exe scripts/register_live_hog_reversal_strategy.py
    .venv\\Scripts\\python.exe scripts/register_live_hog_reversal_strategy.py --dry-run

流程
----
1. 把 research/live_hog 的 LH_continuous.csv（2021-02-01 ~ 最新）写入平台行情库 LH0；
2. 注册 / 更新策略（AkQuant 单文件，含内嵌注册仓单分数）；
3. 跑平台回测（domestic 引擎，期货、允许做空、1 手口径参数）；
4. 把最新成功回测发布为仿真账户（auto_start=True，开启每日信号推送）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.db.models import BacktestRun, StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.schemas.simulation import SimulationExecutionConfig, SimulationPublishRequest  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.backtest.runner import BacktestSpec, execute  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.simulation.publisher import publish_from_backtest  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

NAME = "生猪反转趋势策略 · LH-REVERSAL"
SYMBOL = "LH0"
MARKET = MarketKey.FUTURES
PERIOD = Period.D1
START = "2021-02-01"
END = "2026-11-25"
SIM_CAPITAL = 250_000.0
BACKTEST_CAPITAL = 500_000.0
BACKTEST_POSITION_PCT = 0.20
SIM_POSITION_PCT = 0.12
MULTIPLIER = 16.0
TICK_SIZE = 5.0
MARGIN_RATE = 0.12
COMMISSION_PER_LOT = 15.0
SLIPPAGE_BPS = 5.0
CODE_PATH = REPO / "research/live_hog/platform/strategy_live_hog_reversal.py"
CSV_PATH = REPO / "research/live_hog/data/raw/LH_continuous.csv"
OUT = REPO / "research/live_hog/platform/platform_backtest_reversal.json"
RESEARCH_METRICS = REPO / "research/live_hog/output/reversal/metrics.json"


def read_frame() -> pd.DataFrame:
    frame = pd.read_csv(CSV_PATH)
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)].reset_index(drop=True)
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
        MARKET, SYMBOL, PERIOD, bars,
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
                        "生猪（LH）反转趋势策略：EMA/MACD/ADX-DMI/唐奇安/回归斜率五指标共振，"
                        "反转确认后做多/做空，趋势衰减或 ATR 止损离场；注册仓单分数过滤，"
                        "每日固定输出多/空/空仓信号。源码来自 research/live_hog，"
                        "回测区间 2021-02-01 ~ 2026-11-25。"
                    ),
                    market=MARKET,
                    symbol=SYMBOL,
                    period=PERIOD,
                    tags=["期货", "生猪", "反转", "趋势", "仓单"],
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
                    StrategyVersionCreate(code=code, params=params, note="同步生猪反转趋势策略"),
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


async def run_backtest(code: str, strategy_id: int, persist: bool) -> dict[str, Any]:
    spec = BacktestSpec(
        code=code,
        market=MARKET,
        symbol=SYMBOL,
        period=PERIOD,
        params={},
        strategy_id=strategy_id,
        bars=5000,
        start=START,
        end=END,
        adjust="none",
        name=NAME,
        initial_capital=BACKTEST_CAPITAL,
        commission_rate=0.0,
        min_commission=0.0,
        slippage_bps=SLIPPAGE_BPS,
        stamp_duty=0.0,
        position_pct=BACKTEST_POSITION_PCT,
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
        persist=persist,
    )
    async with SessionFactory() as session:
        result = await execute(session, spec)
    m = result.metrics.model_dump()
    curve = result.equity_curve
    return {
        "run_id": result.run_id,
        "engine": result.engine,
        "status": result.status,
        "metrics": {
            key: m.get(key)
            for key in ("annual_return", "max_drawdown", "sharpe_ratio", "total_return",
                        "final_equity", "trade_count", "win_rate", "profit_factor")
        },
        "bars": len(curve),
        "first_bar": curve[0].time if curve else "",
        "last_bar": curve[-1].time if curve else "",
        "error": result.error,
    }


async def publish_account(strategy_id: int, run_id: int) -> dict[str, Any]:
    payload = SimulationPublishRequest(
        account_name="生猪反转趋势策略 · LH-REVERSAL · 仿真",
        notional_capital=SIM_CAPITAL,
        params={},
        auto_start=True,
        execution=SimulationExecutionConfig(
            symbols=[],
            poll_interval_seconds=1800,
            snapshot_interval_seconds=1800,
            history_bars=800,
            position_pct=SIM_POSITION_PCT,
            allow_short=True,
            signal_push_enabled=True,
            signal_push_morning="08:55",
            signal_push_close="14:50",
            signal_push_night="",
            signal_push_close_always=True,
            contract_multiplier=MULTIPLIER,
            margin_rate=MARGIN_RATE,
            lot_size=1,
            tick_size=TICK_SIZE,
            commission_per_lot=COMMISSION_PER_LOT,
            slippage_bps=SLIPPAGE_BPS,
            commission_rate=0.0,
            min_commission=0.0,
            stamp_duty=0.0,
        ),
    )
    async with SessionFactory() as session:
        response = await publish_from_backtest(session, run_id, payload)
        await session.commit()
    account = response.account
    return {
        "account_id": account.id,
        "name": account.name,
        "status": account.status,
        "auto_start": account.auto_start,
        "strategy_id": strategy_id,
        "backtest_run_id": run_id,
        "notional_capital": account.notional_capital,
        "execution": account.execution,
        "superseded_id": response.superseded_id,
        "warning": response.warning,
    }


async def main(dry_run: bool) -> None:
    await init_db()
    frame = read_frame()
    store_info = None if dry_run else write_store(frame)
    code = CODE_PATH.read_text(encoding="utf-8")
    strategy, info = await ensure_strategy(code)
    print(f"strategy id={info['strategy_id']} action={info['action']} v{info['latest_version']}")

    backtest = await run_backtest(code, strategy.id, persist=not dry_run)
    print("platform backtest:", json.dumps(backtest["metrics"], ensure_ascii=False),
          f"bars={backtest['bars']} run={backtest['run_id']}")

    # 平台信号复现：用同一行情校验平台代码输出 vs 研究信号
    sys.path.insert(0, str(REPO / "research" / "live_hog" / "src"))
    from lh.receipts import load_receipts  # noqa: PLC0415
    from lh.reversal import ReversalParams, generate_reversal_signals  # noqa: PLC0415

    best_payload = json.loads((REPO / "research/live_hog/output/optimization/best_params.json").read_text(encoding="utf-8"))
    best = ReversalParams(**{k: v for k, v in best_payload["best_params"].items() if k in ReversalParams().__dict__})
    receipts = load_receipts(REPO / "research/live_hog/data/raw/lh_receipts.csv")
    research_target = generate_reversal_signals(frame, receipts, best)["target"].to_numpy()
    platform_sig, _ = strategy_runtime.generate_signals(code, frame)
    mismatch = int((platform_sig.to_numpy().astype(int) != research_target).sum())

    account = None
    if not dry_run:
        async with SessionFactory() as session:
            run = await session.scalar(
                select(BacktestRun)
                .where(BacktestRun.strategy_id == strategy.id, BacktestRun.status == "success")
                .order_by(BacktestRun.id.desc())
                .limit(1)
            )
        if run is not None:
            account = await publish_account(strategy.id, run.id)
            print("simulation account:", json.dumps(account, ensure_ascii=False, default=str))

    research_metrics = (
        json.loads(RESEARCH_METRICS.read_text(encoding="utf-8")) if RESEARCH_METRICS.exists() else {}
    )
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "strategy": {"name": NAME, "id": info["strategy_id"], **info},
        "research": {
            "code": str(CODE_PATH.relative_to(REPO)).replace("\\", "/"),
            "csv": str(CSV_PATH.relative_to(REPO)).replace("\\", "/"),
            "rows": int(len(frame)),
            "range": [START, END],
            "metrics_full_sample": research_metrics,
        },
        "platform": {
            "backtest": backtest,
            "signal_reproduction": {
                "bars": int(len(frame)),
                "mismatch": mismatch,
                "identical": mismatch == 0,
            },
            "store": store_info,
        },
        "simulation": account,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"signal mismatch: {mismatch} / {len(frame)}")
    print(f"output: {OUT}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.dry_run))
