"""把尾盘策略与审计回测注册到平台策略库。"""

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
os.chdir(BACKEND)

from app.db.models import BacktestRun, Strategy, StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.market import MarketKey, Period  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

RESULTS = ROOT / "results" / "final_results.json"
STRATEGY_CODE = ROOT / "strategy.py"
STRATEGY_NAME = "尾盘买·次日早盘卖 · LS-REVERSAL"
RUN_NAME = "LS-REVERSAL · 2024-11→2026-11 尾盘买次日早盘卖回测"

DESCRIPTION = (
    "每天 14:05 左右用缩量回踩、低收盘位置、低 ATR 的低波动反转规则选主板/创业板股票，"
    "排除科创板、北交所、ST 与涨跌停/一字板，次日 10:00 前卖出。"
    "研究口径用 T 日收盘代理 14:05、T+1 开盘代理 10:00；两年 378 只样本、510 笔交易，"
    "全样本 -19.47%、最大回撤 -21.05%，扣 15bp 往返成本后仍为负。"
    "结论：该方向不适合真实资金，代码保留用于仿真与后续研究。"
)


def _params(variant: dict[str, Any]) -> dict[str, Any]:
    rule = variant["rule"]
    return {
        "top_n": rule["top_n"],
        "vol_ratio_max": rule["vol_max"],
        "close_pos_max": rule["pos_max"],
        "rsi_min": rule["rsi_min"],
        "rsi_max": rule["rsi_max"],
        "mom5_min": rule["mom_min"],
        "mom5_max": rule["mom_max"],
        "ma20_min": rule["ma20_min"],
        "ma20_max": rule["ma20_max"],
        "atr_min": rule["atr_min"],
        "atr_max": rule["atr_max"],
        "min_amount": rule["amount_min"],
        "use_market_filter": rule["market_filter"],
    }


async def ensure_strategy(session) -> tuple[Strategy, str]:
    code = STRATEGY_CODE.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    defaults = strategy_runtime.default_params(namespace.param_specs)
    existing = await manager.get_strategy_by_name(session, STRATEGY_NAME)
    if existing is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=STRATEGY_NAME,
                description=DESCRIPTION,
                market=MarketKey.A_SHARE,
                symbol="LS_REVERSAL",
                period=Period.D1,
                tags=["A股", "尾盘买入", "次日早盘卖出", "低波动反转", "日频"],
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
            StrategyVersionCreate(code=code, params=defaults, note="注册尾盘策略源码"),
        )
        action = "version_added"
    else:
        action = "reused"
    strategy.description = DESCRIPTION
    strategy.tags = ["A股", "尾盘买入", "次日早盘卖出", "低波动反转", "日频"]
    strategy.params = defaults
    await session.commit()
    await session.refresh(strategy)
    return strategy, action


def _equity_payload(result: dict[str, Any], initial: float) -> tuple[list[dict], list[dict]]:
    points: list[dict[str, Any]] = []
    drawdowns: list[dict[str, Any]] = []
    for item in result["equity_curve"]:
        equity = initial * float(item["equity"])
        points.append(
            {
                "time": f"{item['time']}T15:00",
                "equity": round(equity, 2),
                "benchmark": 0.0,
                "drawdown": float(item["drawdown"]),
                "position": float(item["position"]),
            }
        )
        drawdowns.append({"time": f"{item['time']}T15:00", "drawdown": float(item["drawdown"])})
    return points, drawdowns


def _trades(result: dict[str, Any], initial: float, top_n: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in result["trades"]:
        entry = float(item["entry_price"])
        allocation = initial / max(1, top_n)
        size = allocation / entry if entry > 0 else 0.0
        commission = allocation * 0.0015
        records.append(
            {
                "symbol": str(item["symbol"]),
                "name": str(item["name"]),
                "sector": "",
                "open_time": f"{item['entry_date']}T15:00",
                "close_time": f"{item['exit_date']}T09:30",
                "direction": "long",
                "open_price": entry,
                "close_price": float(item["exit_price"]),
                "size": round(size, 4),
                "pnl": round(allocation * float(item["return_pct"]), 2),
                "return_pct": float(item["return_pct"]),
                "commission": round(commission, 2),
                "holding_bars": 1,
                "exit_reason": "next_morning_open",
            }
        )
    return records


async def persist_backtest(session, strategy: Strategy, result: dict[str, Any], *, replace: bool) -> BacktestRun:
    code = STRATEGY_CODE.read_text(encoding="utf-8")
    variant = next(item for item in result["variants"] if item["key"] == result["selected"])
    params = _params(variant)
    metrics = variant["full"]
    stats = variant["trade_stats"]
    initial = 1_000_000.0
    final_equity = initial * (1.0 + float(metrics["total_return"]))
    equity_curve, drawdown_curve = _equity_payload(result, initial)
    trades = _trades(result, initial, int(params["top_n"]))
    logs = [
        "口径：T 日收盘价代理 14:05 尾盘买入，T+1 开盘价代理 10:00 卖出。",
        "股票池：378 只主板/创业板，排除科创板 688/689、北交所 4/8/92、ST/退市。",
        "过滤：当日涨停/跌停/一字板不参与；T+1 开盘跌停或停牌最多顺延 5 个交易日。",
        "成本：佣金 6bp + 印花税 5bp + 滑点 4bp，合计 15bp/次往返。",
        "训练期 2024-11-18→2025-11-17，验证期 2025-11-18→2026-11-13。",
        f"结论：全样本 {metrics['total_return'] * 100:.2f}%、最大回撤 {metrics['max_drawdown'] * 100:.2f}%，"
        "扣成本后为负，不建议真实资金使用。",
        "平台组合引擎只能下一交易日开盘成交，平台内实际成交时点与研究的尾盘口径不同。",
    ]
    benchmark_return = float(
        result.get("benchmark", {}).get("metrics", {}).get("total_return", 0.0)
    )
    run_metrics = {
        "initial_capital": initial,
        "final_equity": round(final_equity, 2),
        "total_return": metrics["total_return"],
        "annual_return": metrics["annual_return"],
        "benchmark_return": benchmark_return,
        "excess_return": round(metrics["total_return"] - benchmark_return, 6),
        "annual_volatility": metrics["annual_volatility"],
        "sharpe_ratio": metrics["sharpe"],
        "sortino_ratio": 0.0,
        "calmar_ratio": metrics["calmar"],
        "max_drawdown": metrics["max_drawdown"],
        "max_drawdown_duration": 0,
        "win_rate": stats.get("win_rate", 0.0),
        "profit_factor": stats.get("profit_factor", 0.0),
        "trade_count": stats.get("trades", 0),
        "avg_win": stats.get("avg_win", 0.0),
        "avg_loss": stats.get("avg_loss", 0.0),
        "avg_holding_bars": 1.0,
        "turnover": float(stats.get("trade_days", 0)),
        "total_commission": round(final_equity * 0.0015, 2),
    }
    existing = (
        await session.execute(
            select(BacktestRun).where(
                BacktestRun.strategy_id == strategy.id,
                BacktestRun.name == RUN_NAME,
            ).order_by(BacktestRun.id.desc())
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
        symbol="LS_REVERSAL",
        period=Period.D1.value,
    )
    run.strategy_version_no = strategy.latest_version
    run.code_snapshot = code
    run.symbols = sorted({trade["symbol"] for trade in trades})
    run.engine = "late_session_research"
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
    args = parser.parse_args()
    result = json.loads(RESULTS.read_text(encoding="utf-8"))

    await init_db()
    async with SessionFactory() as session:
        strategy, action = await ensure_strategy(session)
        run = await persist_backtest(session, strategy, result, replace=args.replace_run)
        strategy = await manager.get_strategy(session, strategy.id)
        if strategy is None:
            raise RuntimeError("策略保存后读取失败")
        versions = list(
            (
                await session.execute(
                    select(StrategyVersion).where(StrategyVersion.strategy_id == strategy.id)
                )
            ).scalars().all()
        )
        snapshot = workspace.snapshot(
            strategy,
            code=STRATEGY_CODE.read_text(encoding="utf-8"),
            versions=versions,
        )
        root = await asyncio.to_thread(workspace.sync_versions, snapshot)
        await asyncio.to_thread(
            workspace.record_backtest,
            strategy.id,
            {
                "run_id": run.id,
                "strategy_id": strategy.id,
                "name": run.name,
                "status": run.status,
                "engine": run.engine,
                "metrics": run.metrics,
                "equity_curve": run.equity_curve,
                "trades": run.trades,
                "logs": run.logs,
            },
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
                    "metrics": run.metrics,
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
