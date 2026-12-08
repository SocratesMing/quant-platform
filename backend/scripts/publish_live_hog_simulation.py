"""把生猪 LH 策略的最新平台回测发布为仿真账户（每日早晚信号）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.db.models import BacktestRun, Strategy  # noqa: E402
from app.db.session import SessionFactory  # noqa: E402
from app.schemas.simulation import SimulationExecutionConfig, SimulationPublishRequest  # noqa: E402
from app.services.simulation.publisher import publish_from_backtest  # noqa: E402

STRATEGY_NAME = "生猪多模型综合信号 · LH-ENSEMBLE"


async def main() -> None:
    async with SessionFactory() as session:
        strategy = await session.scalar(select(Strategy).where(Strategy.name == STRATEGY_NAME))
        if strategy is None:
            raise SystemExit(f"没有找到策略：{STRATEGY_NAME}")
        run = await session.scalar(
            select(BacktestRun)
            .where(BacktestRun.strategy_id == strategy.id, BacktestRun.status == "success")
            .order_by(BacktestRun.id.desc())
            .limit(1)
        )
        if run is None:
            raise SystemExit("没有找到生猪策略的成功平台回测，请先运行 register_live_hog_strategy.py")
        print(f"发布回测 run={run.id} symbol={run.symbol} market={run.market}")
        payload = SimulationPublishRequest(
            account_name="生猪多模型综合信号 · LH-ENSEMBLE · 仿真",
            notional_capital=250_000.0,
            params={},
            auto_start=True,
            execution=SimulationExecutionConfig(
                symbols=[],
                poll_interval_seconds=1800,
                snapshot_interval_seconds=1800,
                history_bars=800,
                position_pct=0.10,
                allow_short=True,
                signal_push_enabled=True,
                contract_multiplier=16.0,
                margin_rate=0.12,
                lot_size=1,
                tick_size=5.0,
                commission_per_lot=15.0,
                slippage_bps=5.0,
                commission_rate=0.0,
                min_commission=0.0,
                stamp_duty=0.0,
            ),
        )
        response = await publish_from_backtest(session, run.id, payload)
        await session.commit()
        print(f"account id={response.account.id} name={response.account.name} status={response.account.status}")
        print(f"warning={response.warning!r}")


if __name__ == "__main__":
    asyncio.run(main())
