"""把 LS-MOM3 重新发布为「每日打分前 5 只」的仿真账户。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import select

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.db.models import BacktestRun, SimulationAccount, Strategy  # noqa: E402
from app.db.session import SessionFactory  # noqa: E402
from app.schemas.simulation import SimulationExecutionConfig, SimulationPublishRequest  # noqa: E402
from app.services.simulation.publisher import publish_from_backtest  # noqa: E402

STRATEGY_NAME = "尾盘强势·三日持有 · LS-MOM3"
ACCOUNT_NAME = "尾盘强势·三日持有 · LS-MOM3 · 前5"


async def main() -> None:
    async with SessionFactory() as session:
        strategy = await session.scalar(select(Strategy).where(Strategy.name == STRATEGY_NAME))
        if strategy is None:
            raise SystemExit(f"找不到策略：{STRATEGY_NAME}")
        run = await session.scalar(
            select(BacktestRun)
            .where(BacktestRun.strategy_id == strategy.id, BacktestRun.status == "success")
            .order_by(BacktestRun.id.desc())
            .limit(1)
        )
        if run is None:
            raise SystemExit("LS-MOM3 没有成功回测，无法发布仿真")

        previous = await session.scalar(
            select(SimulationAccount)
            .where(SimulationAccount.strategy_id == strategy.id)
            .order_by(SimulationAccount.id.desc())
            .limit(1)
        )
        universe: list[str] = []
        if previous is not None:
            universe = [str(item) for item in (previous.execution or {}).get("symbols") or []]
        if not universe:
            universe = [str(item) for item in (previous.params or {}).get("universe", []) if item]
        if len(universe) < 50:
            raise SystemExit(f"候选池异常：{len(universe)} 只")

        print(
            json.dumps(
                {
                    "strategy_id": strategy.id,
                    "latest_version": strategy.latest_version,
                    "run_id": run.id,
                    "universe": len(universe),
                    "previous_account": previous.id if previous else None,
                },
                ensure_ascii=False,
            )
        )
        payload = SimulationPublishRequest(
            account_name=ACCOUNT_NAME,
            notional_capital=1_000_000.0,
            params={"top_n": 5},
            auto_start=True,
            execution=SimulationExecutionConfig(
                symbols=universe,
                auction_source="fuyao",
                external_scheduler=False,
                poll_interval_seconds=1800,
                snapshot_interval_seconds=1800,
                history_bars=800,
                position_pct=1.0,
                allow_short=False,
                signal_push_enabled=True,
                commission_rate=0.0003,
                min_commission=5.0,
                slippage_bps=2.0,
                stamp_duty=0.0005,
            ),
        )
        response = await publish_from_backtest(session, run.id, payload)
        await session.commit()
        print(
            json.dumps(
                {
                    "account_id": response.account.id,
                    "name": response.account.name,
                    "status": response.account.status,
                    "warning": response.warning,
                    "top_n": response.account.params.get("top_n"),
                    "symbols": len(response.account.execution.get("symbols") or []),
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
