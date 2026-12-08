"""把 T+0 纳指 ETF 隔夜反转策略与两年组合回测注册到平台。

运行前先执行 ``backtest_nasdaq.py`` 生成 ``results/nasdaq_gap.json``。
"""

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

RESULTS = ROOT / "results" / "nasdaq_gap.json"
STRATEGY_CODE = ROOT / "strategy_nasdaq.py"
STRATEGY_NAME = "T+0 纳指ETF 隔夜反转 · 缺口选择"
OLD_STRATEGY_NAME = "T+0 ETF 首小时动量 · 同日平仓"
RUN_NAME = "T+0 纳指ETF 隔夜反转 · 2024-11→2026-11 组合回测"

DESCRIPTION = (
    "T+0 纳指 ETF 隔夜反转：上一交易日纳斯达克综合指数（^IXIC）收益≤-0.1% 时，"
    "在 159509、513100、513300、159941、159632 五只 T+0 纳指 ETF 中，选择当日开盘缺口"
    "（开盘/昨收-1）最小的一只，09:30 开盘买入，15:00 收盘卖出，不隔夜。"
    "2024-11-20→2026-11-19 组合 +70.13%，年化 31.80%，最大回撤 -3.21%，Sharpe 2.64，"
    "199 笔，胜率 60.3%；训练期 +25.39%，验证期 +35.68%。"
)


def _params(payload: dict[str, Any]) -> dict[str, Any]:
    params = payload["params"]
    return {
        "ixic_threshold": params.get("ixic_threshold"),
        "gap_max": params.get("gap_max"),
        "vol_min": params.get("vol_min"),
        "stop_loss": params.get("stop_loss"),
        "take_profit": params.get("take_profit"),
        "tick_size": params.get("tick_size"),
        "commission_bps": params.get("commission_bps"),
        "slippage_bps": params.get("slippage_bps"),
        "initial_capital": params.get("initial_capital"),
    }


def _equity(payload: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    points = []
    drawdowns = []
    for item in payload["equity_curve"]:
        points.append(
            {
                "time": item["time"],
                "equity": round(float(item["equity"]), 2),
                "benchmark": round(float(item.get("benchmark", 0.0)), 2),
                "drawdown": round(float(item.get("drawdown", 0.0)), 6),
                "position": int(item.get("position", 0)),
            }
        )
        drawdowns.append({"time": item["time"], "drawdown": round(float(item.get("drawdown", 0.0)), 6)})
    return points, drawdowns


def _trades(payload: dict[str, Any], initial: float) -> list[dict]:
    records = []
    for item in payload["trades"]:
        date = str(item["date"])[:10]
        entry = float(item["entry_price"])
        size = initial / entry if entry > 0 else 0.0
        records.append(
            {
                "symbol": item["symbol"],
                "name": item["name"],
                "sector": "",
                "open_time": f"{date}T09:30",
                "close_time": f"{date}T15:00",
                "direction": "long",
                "open_price": round(entry, 4),
                "close_price": round(float(item["exit_price"]), 4),
                "size": round(size, 2),
                "pnl": round(initial * float(item["net_return"]), 2),
                "return_pct": round(float(item["net_return"]), 6),
                "commission": round(initial * float(item["cost_bp"]) / 1e4, 2),
                "holding_bars": 5,
                "exit_reason": str(item["exit_reason"]),
            }
        )
    return records


async def ensure_strategy(session, code: str, defaults: dict[str, Any]) -> tuple[Strategy, str]:
    strategy = await manager.get_strategy_by_name(session, STRATEGY_NAME)
    if strategy is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=STRATEGY_NAME,
                description=DESCRIPTION,
                market=MarketKey.A_SHARE,
                symbol="T0_NDX",
                period=Period.D1,
                tags=["T+0", "纳指", "隔夜反转", "缺口选择", "不隔夜"],
                params=defaults,
                code=code,
            ),
        )
        action = "created"
    else:
        latest = strategy.versions[0] if strategy.versions else None
        if latest is None or latest.code != code:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(code=code, params=defaults, note="T+0 纳指反转研究版"),
            )
            action = "version_added"
        else:
            action = "reused"
        strategy.description = DESCRIPTION
        strategy.symbol = "T0_NDX"
        strategy.period = Period.D1.value
        strategy.tags = ["T+0", "纳指", "隔夜反转", "缺口选择", "不隔夜"]
        strategy.params = defaults
        await session.commit()
        await session.refresh(strategy)
    return strategy, action


async def archive_old(session) -> None:
    old = await manager.get_strategy_by_name(session, OLD_STRATEGY_NAME)
    if old is not None and old.status != "archived":
        await manager.set_status(session, old, "archived")
        print(f"已归档旧策略 #{old.id}：{old.name}")


async def persist(session, strategy: Strategy, payload: dict[str, Any], code: str) -> BacktestRun:
    initial = float(payload["params"]["initial_capital"])
    equity_curve, drawdown_curve = _equity(payload)
    trades = _trades(payload, initial)
    logs = [
        "信号：上一交易日 ^IXIC 收益 <= -0.1%（美股收盘早于 A 股开盘，无前视）。",
        "选品：159509、513100、513300、159941、159632 中当日开盘缺口最小的一只。",
        "成交：09:30 开盘买入，15:00 收盘卖出，不持有隔夜；单日最多 1 笔，100% 资金。",
        "成本：1 个最小变动价位往返价差 + 佣金 1bp + 滑点 2bp（159509 约 7.8bp/往返）。",
        "训练 2024-11-20→2025-11-19；验证 2025-11-20→2026-11-19。",
        f"全样本 +{payload['metrics']['total_return'] * 100:.2f}%，年化 {payload['metrics']['annual_return'] * 100:.2f}%，"
        f"最大回撤 {payload['metrics']['max_drawdown'] * 100:.2f}%，Sharpe {payload['metrics']['sharpe_ratio']:.2f}，"
        f"{payload['metrics']['trade_count']} 笔，胜率 {payload['metrics']['win_rate'] * 100:.1f}%。",
        f"训练期 +{payload['phases']['train']['total_return'] * 100:.2f}%，"
        f"验证期 +{payload['phases']['validation']['total_return'] * 100:.2f}%。",
        "相关性：策略日收益与沪深300 0.163，与上一交易日纳指 -0.220（反转暴露）。",
        "平台单标的引擎无法读取 ^IXIC 或做 5 只横截面选择，本回测为研究快照；"
        "策略代码为单标的缺口过滤参考实现，09:30 信号在平台会晚一根 K 线成交。",
        "成本压力：1.5x 仍 +56.9%，2.0x +44.6%；实盘需用限价单控制价差。",
        "研究结论仅用于仿真与策略研究，不构成投资建议。",
    ]
    run = BacktestRun(
        strategy_id=strategy.id,
        name=RUN_NAME,
        market=MarketKey.A_SHARE.value,
        symbol="159509",
        period=Period.D1.value,
        strategy_version_no=strategy.latest_version,
        code_snapshot=code,
        symbols=[item["symbol"] for item in payload["universe"]],
        engine="t0_nasdaq_gap_research",
        status="success",
        params=_params(payload),
        metrics=dict(payload["metrics"]),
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
    defaults = _params(payload)

    await init_db()
    async with SessionFactory() as session:
        await archive_old(session)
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
                    "metrics": {
                        "total_return": run.metrics.get("total_return"),
                        "max_drawdown": run.metrics.get("max_drawdown"),
                        "sharpe_ratio": run.metrics.get("sharpe_ratio"),
                        "trade_count": run.metrics.get("trade_count"),
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
