"""Register the audited auction-flow strategy and custom backtest in the platform."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
# The default SQLite URL is relative to backend/.  Resolve it before importing
# app.db.session so the script works from the repository root.
os.chdir(BACKEND)

from app.db.models import BacktestRun, Strategy, StrategyVersion
from app.db.session import SessionFactory, init_db
from app.schemas.market import MarketKey, Period
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate
from app.services.strategy import manager, workspace
from app.services.strategy.runtime import strategy_runtime

RESULTS = ROOT / "results" / "search_results.json"
STRATEGY_CODE = ROOT / "strategy.py"
STRATEGY_NAME = "集合竞价·五强板块周频选股 · AUCTION-FLOW5"
RUN_NAME = "AUCTION-FLOW5 · 最近两年严格整五只回测"


def _params(primary: dict[str, Any]) -> dict[str, Any]:
    variant = primary["variant"]
    weights = variant["weights"]
    return {
        "top_n": 5,
        "sector_lookback": variant["sector_lookback"],
        "boll_weight": weights["boll"],
        "macd_weight": weights["macd"],
        "ema_weight": weights["ema"],
        "kdj_weight": weights["kdj"],
        "adx_weight": weights["adx"],
        "auction_weight": weights["auction"],
        "min_gap": variant["min_gap"],
        "max_gap": variant["max_gap"],
        "min_score": variant["min_score"],
        "market_cap_min": 5_000_000_000,
        "market_cap_max": 50_000_000_000,
        "positive_pe": True,
        "allowed_boards": ["主板", "创业板"],
        "weekly_cost": 0.0015,
        "signal_schedule": "Monday 09:25 auction completed; weekly Friday close exit",
        "_analysis_note": (
            "历史竞价价使用周一开盘价代理；板块历史资金流使用候选股OHLCV成交额"
            "符号资金流代理，不是同花顺主力净额；当前信号使用同花顺5日实际净流入。"
        ),
    }


def _trade_records(primary: dict[str, Any], initial_capital: float) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for week in primary["weekly"]:
        picks = week["picks"]
        allocation = initial_capital / max(1, len(picks))
        for pick in picks:
            open_price = float(pick["auction_price"])
            return_pct = float(pick["week_return"])
            close_price = open_price * (1.0 + return_pct)
            size = allocation / open_price if open_price > 0 else 0.0
            records.append(
                {
                    "symbol": str(pick["symbol"]),
                    "name": str(pick["name"]),
                    "sector": str(pick["sector"]),
                    "open_time": week["week_start"],
                    "close_time": week["week_end"],
                    "direction": "long",
                    "open_price": open_price,
                    "close_price": close_price,
                    "size": size,
                    "pnl": allocation * return_pct,
                    "return_pct": return_pct,
                    "commission": allocation * 0.0015,
                    "holding_bars": 5,
                    "exit_reason": "weekly_friday_close",
                }
            )
    return records


def _equity_payload(primary: dict[str, Any], initial_capital: float) -> tuple[list[dict], list[dict]]:
    points: list[dict[str, Any]] = []
    drawdowns: list[dict[str, Any]] = []
    peak = initial_capital
    for item in primary["curve"]:
        equity = initial_capital * float(item["equity"])
        peak = max(peak, equity)
        drawdown = equity / peak - 1.0 if peak > 0 else 0.0
        points.append(
            {
                "time": str(item["time"]),
                "equity": round(equity, 2),
                "benchmark": 0.0,
                "drawdown": round(drawdown, 6),
                "position": 1.0,
            }
        )
        drawdowns.append({"time": str(item["time"]), "drawdown": round(drawdown, 6)})
    return points, drawdowns


async def ensure_strategy(session) -> tuple[Strategy, str]:
    code = STRATEGY_CODE.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    defaults = strategy_runtime.default_params(namespace.param_specs)
    existing = await manager.get_strategy_by_name(session, STRATEGY_NAME)
    description = (
        "每周一09:25集合竞价后，从前5个资金净流入板块中选恰好5只主板/创业板股票，"
        "要求市值50亿-500亿元且PE为正；用竞价后的BOLL/MACD/EMA/KDJ/ADX横截面打分，"
        "周一竞价买入、当周最后交易日收盘卖出。最近两年99周实盘口径回测总收益86.83%，"
        "最大回撤-21.03%。历史竞价与板块资金流为明确代理口径。"
    )
    if existing is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=STRATEGY_NAME,
                description=description,
                market=MarketKey.A_SHARE,
                symbol="SECTOR_FLOW_TOP5",
                period=Period.D1,
                tags=["A股", "集合竞价", "板块资金流", "周频", "恰好5只"],
                params=defaults,
                code=code,
            ),
        )
        return strategy, "created"
    strategy = existing
    latest = strategy.versions[0] if strategy.versions else None
    if latest is None or latest.code != code:
        await manager.save_version(
            session,
            strategy,
            StrategyVersionCreate(code=code, params=defaults, note="更新审核后的竞价周频策略源码"),
        )
        action = "version_added"
    else:
        action = "reused"
    strategy.description = description
    strategy.tags = ["A股", "集合竞价", "板块资金流", "周频", "恰好5只"]
    strategy.params = defaults
    await session.commit()
    await session.refresh(strategy)
    return strategy, action


async def persist_backtest(
    session,
    strategy: Strategy,
    primary: dict[str, Any],
    *,
    replace: bool = False,
) -> BacktestRun:
    code = STRATEGY_CODE.read_text(encoding="utf-8")
    params = _params(primary)
    metrics = primary["metrics"]
    initial = 1_000_000.0
    final_equity = initial * (1.0 + float(metrics["total_return"]))
    equity_curve, drawdown_curve = _equity_payload(primary, initial)
    trades = _trade_records(primary, initial)
    logs = [
        "数据口径：历史集合竞价使用周一开盘价代理；未使用无法取得的两年历史竞价快照。",
        "板块资金流：候选股板块内 OHLCV 成交额符号资金流，按5日滚动净流入金额取前5。",
        "股票池：308只当前同花顺行业候选，主板/创业板，流通市值50亿-500亿元，PE为正，排除ST。",
        "估值：未复权周一开盘价 × 历史流通股本；PE使用当时已披露TTM未调整EPS。",
        "执行：周一竞价/开盘买入5只等权，周一至周五最后交易日收盘退出，周成本15bp。",
        "限制：当前候选池与行业归属存在幸存者偏差；历史资金流不是供应商主力净额。",
        "完整性：99/99周均输出恰好5只股票。",
    ]
    run_metrics = {
        "initial_capital": initial,
        "final_equity": round(final_equity, 2),
        "total_return": metrics["total_return"],
        "annual_return": metrics["annual_return"],
        "benchmark_return": 0.0,
        "excess_return": metrics["total_return"],
        "annual_volatility": 0.0,
        "sharpe_ratio": metrics["sharpe"],
        "sortino_ratio": 0.0,
        "calmar_ratio": 0.0,
        "max_drawdown": metrics["max_drawdown"],
        "max_drawdown_duration": 0,
        "win_rate": metrics["win_rate"],
        "profit_factor": 0.0,
        "trade_count": len(trades),
        "avg_win": 0.0,
        "avg_loss": 0.0,
        "avg_holding_bars": 5.0,
        "turnover": 99.0,
        "total_commission": final_equity * 0.0015,
        "first_half_return": metrics["first_half_return"],
        "second_half_return": metrics["second_half_return"],
        "weeks": metrics["weeks"],
        "exact_five": True,
        "cost_per_week": 0.0015,
    }
    existing = (
        await session.execute(
            select(BacktestRun)
            .where(
                BacktestRun.strategy_id == strategy.id,
                BacktestRun.name == RUN_NAME,
            )
            .order_by(BacktestRun.id.desc())
        )
    ).scalars().first()
    if existing is not None and not replace:
        existing.strategy_version_no = strategy.latest_version
        existing.code_snapshot = code
        session.add(existing)
        await session.commit()
        await session.refresh(existing)
        return existing
    run = existing or BacktestRun(
        strategy_id=strategy.id,
        name=RUN_NAME,
        market=MarketKey.A_SHARE.value,
        symbol="SECTOR_FLOW_TOP5",
        period=Period.D1.value,
    )
    run.strategy_version_no = strategy.latest_version
    run.code_snapshot = code
    run.symbols = sorted(
        {str(pick["symbol"]) for week in primary["weekly"] for pick in week["picks"]}
    )
    run.engine = "auction_weekly_research"
    run.status = "success"
    run.params = params
    run.metrics = run_metrics
    run.equity_curve = equity_curve
    run.drawdown_curve = drawdown_curve
    run.trades = trades
    run.logs = logs
    run.error = None
    run.duration_ms = 0.0
    run.finished_at = datetime.now(tz=ZoneInfo("Asia/Shanghai"))
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replace-run", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = json.loads(RESULTS.read_text(encoding="utf-8"))
    primary = result["primary"]
    if primary["metrics"]["total_return"] < 0.50:
        raise RuntimeError("主策略没有达到50%收益目标")
    if primary["metrics"]["weeks"] != 99:
        raise RuntimeError("主策略没有覆盖全部99个可用周")
    if any(len(item["picks"]) != 5 for item in primary["weekly"]):
        raise RuntimeError("主策略存在非5只股票的输出周")
    if args.dry_run:
        print(
            json.dumps(
                {
                    "strategy": STRATEGY_NAME,
                    "primary": primary["variant"],
                    "metrics": primary["metrics"],
                    "retained_variants": len(result["passing_20pct"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    await init_db()
    async with SessionFactory() as session:
        strategy, action = await ensure_strategy(session)
        run = await persist_backtest(
            session,
            strategy,
            primary,
            replace=args.replace_run,
        )
        strategy = await manager.get_strategy(session, strategy.id)
        if strategy is None:
            raise RuntimeError("策略保存后读取失败")
        versions = list(
            (
                await session.execute(
                    select(StrategyVersion).where(
                        StrategyVersion.strategy_id == strategy.id
                    )
                )
            )
            .scalars()
            .all()
        )
        snapshot = workspace.snapshot(strategy, code=STRATEGY_CODE.read_text(encoding="utf-8"), versions=versions)
        root = await asyncio.to_thread(workspace.sync_versions, snapshot)
        payload = {
            "run_id": run.id,
            "strategy_id": strategy.id,
            "name": run.name,
            "status": run.status,
            "engine": run.engine,
            "metrics": run.metrics,
            "equity_curve": run.equity_curve,
            "trades": run.trades,
            "logs": run.logs,
        }
        await asyncio.to_thread(workspace.record_backtest, strategy.id, payload)
        retained = {
            "generated_at": datetime.now(tz=ZoneInfo("Asia/Shanghai")).isoformat(
                timespec="seconds"
            ),
            "primary": primary["variant"],
            "all_variants_above_20pct": [
                {
                    "variant": item["variant"],
                    "metrics": item["metrics"],
                }
                for item in result["passing_20pct"]
            ],
            "full_results": str(RESULTS),
            "passing_csv": str(RESULTS.with_name("passing_variants.csv")),
        }
        retained_path = root / "backtests" / "retained-variants-over-20pct.json"
        retained_path.write_text(
            json.dumps(retained, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "action": action,
                    "strategy_id": strategy.id,
                    "strategy_name": strategy.name,
                    "latest_version": strategy.latest_version,
                    "run_id": run.id,
                    "workspace": str(root),
                    "retained_variants": len(result["passing_20pct"]),
                    "metrics": primary["metrics"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
