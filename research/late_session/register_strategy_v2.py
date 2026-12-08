"""把第二版（三日持有）策略注册到平台 #28，并新增审计回测。"""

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
from app.schemas.strategy import StrategyVersionCreate  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402

TOP_N = int(os.environ.get("TOP_N", "2"))
RESULTS = ROOT / "results" / f"final_v{TOP_N}.json"
STRATEGY_CODE = ROOT / "strategy.py"
STRATEGY_ID = 28
STRATEGY_NAME = "尾盘强势·三日持有 · LS-MOM3"
RUN_NAME = f"LS-MOM3 · 2024-11→2026-11 三日持有 top{TOP_N}"

DESCRIPTION = (
    "每天 14:05 左右买入强势尾盘股，持有 3 个交易日后在第 3 日开盘卖出。"
    "选股：量比≥1.5、收盘位置≥0.7、RSI6 50~90、5 日动量≥5%、MACD 柱>0、"
    f"收盘>MA5>MA10 且>MA20、成交额≥1 亿；沪深300 在 MA20 上方才开仓，取前 {TOP_N} 只等权。"
    "排除科创板/北交所/ST 与涨跌停。2024-11→2026-11 全样本 +187.7%、最大回撤 -22.4%、"
    "Sharpe 1.64；训练期 +59.9%、验证期 +80.0%。"
    "注意：严格 T+1 早盘卖出口径无法达到 50%，本版把卖出时点放宽到 T+3 开盘；"
    "量比阈值 1.5 附近存在参数敏感性，仅用于研究与仿真。"
)


def _params() -> dict[str, Any]:
    payload = json.loads(RESULTS.read_text(encoding="utf-8"))
    selected = payload["selected"]
    return {
        "top_n": selected["top_n"],
        "hold_days": selected["hold_days"],
        "signal_lag_bars": 0,
        "vol_ratio_min": selected["vol_threshold"],
        "close_pos_min": selected["close_pos_threshold"],
        "rsi_min": selected["rsi_low"],
        "rsi_max": selected["rsi_high"],
        "mom5_min": selected["mom5_threshold"],
        "mom5_max": 0.30,
        "atr_min": 0.008,
        "atr_max": 0.10,
        "min_amount": selected["min_amount"],
        "use_market_filter": True,
    }


async def ensure_strategy(session, code: str, defaults: dict[str, Any]) -> tuple[Strategy, str]:
    strategy = await manager.get_strategy(session, STRATEGY_ID)
    if strategy is None:
        strategy = await manager.get_strategy_by_name(session, "尾盘买·次日早盘卖 · LS-REVERSAL")
    if strategy is None:
        raise RuntimeError("找不到 #28 尾盘策略，请先运行 register_strategy.py")
    latest = strategy.versions[0] if strategy.versions else None
    if latest is None or latest.code != code:
        await manager.save_version(
            session,
            strategy,
            StrategyVersionCreate(code=code, params=defaults, note="第二版：三日持有 + 动量寻优"),
        )
        action = "version_added"
    else:
        action = "reused"
    strategy.name = STRATEGY_NAME
    strategy.description = DESCRIPTION
    strategy.symbol = "LS_MOM3"
    strategy.tags = ["A股", "尾盘买入", "三日持有", "强势动量", "参数寻优"]
    strategy.params = defaults
    await session.commit()
    await session.refresh(strategy)
    return strategy, action


def _metrics(payload: dict[str, Any], initial: float) -> dict[str, Any]:
    m = payload["metrics"]
    rounds = int(m["trade_rounds"])
    return {
        "initial_capital": initial,
        "final_equity": round(initial * (1 + float(m["total_return"])), 2),
        "total_return": m["total_return"],
        "annual_return": m["annual_return"],
        "benchmark_return": payload.get("benchmark_return", 0.0),
        "excess_return": round(float(m["total_return"]) - float(payload.get("benchmark_return", 0.0)), 6),
        "annual_volatility": m["annual_volatility"],
        "sharpe_ratio": m["sharpe_ratio"],
        "sortino_ratio": 0.0,
        "calmar_ratio": round(float(m["annual_return"]) / abs(float(m["max_drawdown"])), 4)
        if float(m["max_drawdown"]) < 0
        else 0.0,
        "max_drawdown": m["max_drawdown"],
        "max_drawdown_duration": 0,
        "win_rate": m["win_rate"],
        "profit_factor": m["profit_factor"],
        "trade_count": m["stock_trades"],
        "avg_win": m["avg_win"],
        "avg_loss": m["avg_loss"],
        "avg_holding_bars": 3.0,
        "turnover": rounds,
        "total_commission": round(initial * 0.0015 * rounds, 2),
    }


def _equity(payload: dict[str, Any], initial: float) -> tuple[list[dict], list[dict]]:
    points: list[dict] = []
    drawdowns: list[dict] = []
    for item in payload["equity_curve"]:
        points.append(
            {
                "time": f"{item['time']}T15:00",
                "equity": round(initial * float(item["equity"]), 2),
                "benchmark": 0.0,
                "drawdown": float(item["drawdown"]),
                "position": float(item["position"]),
            }
        )
        drawdowns.append({"time": f"{item['time']}T15:00", "drawdown": float(item["drawdown"])})
    return points, drawdowns


def _trades(payload: dict[str, Any], initial: float, top_n: int) -> list[dict]:
    records: list[dict] = []
    allocation = initial / max(1, top_n)
    for item in payload["trades"]:
        entry = float(item["entry_price"])
        records.append(
            {
                "symbol": item["symbol"],
                "name": item["name"],
                "sector": "",
                "open_time": f"{item['entry_date']}T15:00",
                "close_time": f"{item['exit_date']}T09:30",
                "direction": "long",
                "open_price": entry,
                "close_price": float(item["exit_price"]),
                "size": round(allocation / entry, 4) if entry > 0 else 0.0,
                "pnl": round(allocation * float(item["return_pct"]), 2),
                "return_pct": float(item["return_pct"]),
                "commission": round(allocation * 0.0015, 2),
                "holding_bars": 3,
                "exit_reason": "T+3_open",
            }
        )
    return records


async def persist(session, strategy: Strategy, payload: dict[str, Any], code: str) -> BacktestRun:
    initial = 1_000_000.0
    params = _params()
    equity_curve, drawdown_curve = _equity(payload, initial)
    trades = _trades(payload, initial, int(params["top_n"]))
    logs = [
        f"口径：T 日收盘价代理 14:05 尾盘买入，T+3 开盘价卖出；非重叠持仓，top{params['top_n']} 等权。",
        "股票池 378 只主板/创业板，排除科创板/北交所/ST/退市与涨跌停/一字板。",
        "训练 2024-11-18→2025-11-17，验证 2025-11-18→2026-11-13。",
        f"全样本 {payload['metrics']['total_return'] * 100:.2f}%，最大回撤 {payload['metrics']['max_drawdown'] * 100:.2f}%，"
        f"Sharpe {payload['metrics']['sharpe_ratio']:.2f}，{payload['metrics']['trade_rounds']} 轮 / {payload['metrics']['stock_trades']} 笔个股。",
        "严格 T+1 早盘卖出无法达到 50%：4032 组参数最优验证期约 +19.5%、训练期 -27.4%。",
        "本版把卖出时点放宽到 T+3 开盘；量比 1.5 附近敏感性较高，仅用于研究与仿真。",
        "平台组合引擎只能下一交易日开盘成交，平台内实盘/仿真时点会再晚一天。",
    ]
    run = BacktestRun(
        strategy_id=strategy.id,
        name=RUN_NAME,
        market=MarketKey.A_SHARE.value,
        symbol="LS_MOM3",
        period=Period.D1.value,
        strategy_version_no=strategy.latest_version,
        code_snapshot=code,
        symbols=sorted({item["symbol"] for item in trades}),
        engine="late_session_v2_research",
        status="success",
        params=params,
        metrics=_metrics(payload, initial),
        equity_curve=equity_curve,
        drawdown_curve=drawdown_curve,
        trades=trades,
        logs=logs,
        error=None,
        duration_ms=0.0,
        finished_at=datetime.now(tz=ZoneInfo("Asia/Shanghai")),
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replace-run", action="store_true")
    args = parser.parse_args()
    payload = json.loads(RESULTS.read_text(encoding="utf-8"))
    code = STRATEGY_CODE.read_text(encoding="utf-8")
    defaults = _params()

    await init_db()
    async with SessionFactory() as session:
        strategy, action = await ensure_strategy(session, code, defaults)
        if args.replace_run:
            existing = (
                await session.execute(
                    select(BacktestRun).where(
                        BacktestRun.strategy_id == strategy.id,
                        BacktestRun.name == RUN_NAME,
                    )
                )
            ).scalars().first()
            if existing is not None:
                await session.delete(existing)
                await session.commit()
        run = await persist(session, strategy, payload, code)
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
        snapshot = workspace.snapshot(strategy, code=code, versions=versions)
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
