"""创建并回测个股跟随 / ETF 资金流的 10×2 策略方案。"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from sqlalchemy import delete

from app.db.models import BacktestRun
from app.db.session import SessionFactory, init_db
from app.schemas.market import MarketKey, Period
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate
from app.services.backtest.runner import BacktestSpec, execute
from app.services.backtest.universe import UNIVERSE_FILE, load_universe_file
from app.services.strategy import manager
from app.services.strategy.portfolio_templates import (
    ETF_FLOW_CODE,
    ETF_SCHEMES,
    STOCK_FOLLOW_CODE,
    STOCK_SCHEMES,
)

SUMMARY_FILE = Path(__file__).resolve().parents[1] / "data" / "cache" / "strategy_reports.json"


async def _ensure_strategy(
    session,  # noqa: ANN001
    *,
    name: str,
    description: str,
    symbol: str,
    tags: list[str],
    code: str,
    params: dict[str, Any],
) -> Any:
    existing = await manager.get_strategy_by_name(session, name)
    if existing is not None:
        await manager.save_version(
            session,
            existing,
            StrategyVersionCreate(
                code=code,
                params=params,
                note="刷新多因子参数方案与最近两年回测口径",
            ),
        )
        return existing
    return await manager.create_strategy(
        session,
        StrategyCreate(
            name=name,
            description=description,
            market=MarketKey.A_SHARE,
            symbol=symbol,
            period=Period.D1,
            tags=tags,
            params=params,
            code=code,
        ),
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description="创建并回测 10×2 组合策略")
    parser.add_argument(
        "--replace-runs",
        action="store_true",
        help="替换本脚本管理的同名策略历史回测，避免重复报告",
    )
    args = parser.parse_args()
    universe = load_universe_file()
    if not universe:
        raise RuntimeError(f"缺少候选池，请先运行 prepare_strategy_research.py（{UNIVERSE_FILE}）")
    stocks = list(universe["stock_universe"])
    etfs = list(universe["etf_universe"])
    start = str(universe.get("backtest_start", "2024-10-24"))
    end = str(universe.get("end", "2026-10-23"))
    await init_db()

    groups = [
        ("个股跟随", STOCK_FOLLOW_CODE, STOCK_SCHEMES, stocks, "沪深300流动池"),
        ("ETF资金流", ETF_FLOW_CODE, ETF_SCHEMES, etfs, "ETF资金流池"),
    ]
    reports: list[dict[str, Any]] = []
    for group_name, code, schemes, symbols, symbol_label in groups:
        for index, scheme in enumerate(schemes, 1):
            params = {
                **scheme,
                "universe": symbols,
                "_backtest_start": start,
                "_backtest_end": end,
                "_analysis_note": (
                    "ETF资金流为成交额加权OHLC资金流代理"
                    if group_name == "ETF资金流"
                    else "个股池为当前沪深300流动性前80"
                ),
            }
            name = f"{group_name} {index:02d}·{scheme['name']}"
            description = (
                f"{scheme['name']}；候选 {len(symbols)} 只；"
                f"止盈 {scheme['take_profit_pct']:.0%} / 止损 {scheme['stop_loss_pct']:.0%} / "
                f"移动止损 {scheme['trailing_stop_pct']:.0%}；"
                f"回测 {start} 至 {end}，允许空仓。"
            )
            async with SessionFactory() as session:
                strategy = await _ensure_strategy(
                    session,
                    name=name,
                    description=description,
                    symbol=symbol_label,
                    tags=[group_name, "10方案", "多因子", "允许空仓"],
                    code=code,
                    params=params,
                )
                strategy_id = strategy.id
                if args.replace_runs:
                    await session.execute(
                        delete(BacktestRun).where(BacktestRun.strategy_id == strategy_id)
                    )
                    await session.commit()
                result = await execute(
                    session,
                    BacktestSpec(
                        code=code,
                        market=MarketKey.A_SHARE,
                        symbol=symbol_label,
                        symbols=symbols,
                        period=Period.D1,
                        params=params,
                        strategy_id=strategy_id,
                        bars=800,
                        start=start,
                        end=end,
                        adjust="qfq",
                        name=name,
                        initial_capital=1_000_000,
                        commission_rate=0.0003,
                        min_commission=5,
                        slippage_bps=2,
                        stamp_duty=0.0005,
                        position_pct=0.95,
                        engine="portfolio",
                        persist=True,
                    ),
                )
            item = {
                "strategy_id": strategy_id,
                "run_id": result.run_id,
                "group": group_name,
                "scheme": scheme["name"],
                "name": name,
                "status": result.status,
                "engine": result.engine,
                "start": start,
                "end": end,
                "metrics": result.metrics.model_dump(),
                "params": params,
                "error": result.error,
            }
            reports.append(item)
            print(
                f"[{len(reports):02d}/20] {name}: run={result.run_id} "
                f"return={result.metrics.total_return:.2%} "
                f"mdd={result.metrics.max_drawdown:.2%} "
                f"sharpe={result.metrics.sharpe_ratio:.2f} "
                f"trades={result.metrics.trade_count}"
            )

    SUMMARY_FILE.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_FILE.write_text(
        json.dumps(
            {
                "generated_at": end,
                "universe_file": str(UNIVERSE_FILE),
                "reports": reports,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"20 个策略与回测报告已写入：{SUMMARY_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
