"""信号明细落库与读取：平仓时保留名称、盈亏与持有时间。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from app.db.models import SimulationAccount, SimulationPosition, SimulationSignal
from app.db.session import SessionFactory, init_db
from app.services.simulation import analytics
from app.services.simulation.signal_push import SimulationSignalNotifier


async def test_close_signal_details_are_persisted_and_returned() -> None:
    await init_db()
    notifier = SimulationSignalNotifier()
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"平仓明细-{uuid.uuid4().hex[:8]}",
            status="stopped",
            auto_start=False,
            strategy_version_no=1,
            code_snapshot="",
            market="a_share",
            symbol="600519",
            period="1d",
            params={},
            execution={"symbols": [], "history_bars": 100},
            notional_capital=200_000,
            cash=100_000,
            equity=200_000,
        )
        session.add(account)
        await session.flush()
        session.add(
            SimulationPosition(
                simulation_id=account.id,
                symbol="600519",
                name="贵州茅台",
                quantity=100,
                available_quantity=100,
                avg_price=1500.0,
                last_price=1700.0,
                market_value=170_000,
                trade_date="2026-11-20",
                opened_at=datetime(2026, 11, 20, 9, 30),
            )
        )
        await session.commit()
        account_id = account.id

        details = await notifier._position_details(
            session,
            account,
            {"600519"},
            {"600519": 1700.0},
            actions={"600519": "close"},
            as_of=datetime(2026, 12, 3, 15, 0),
        )
        assert details["600519"]["name"] == "贵州茅台"
        assert details["600519"]["pnl"] == 20_000.0
        assert details["600519"]["pnl_pct"] == 0.133333
        assert details["600519"]["holding_days"] == 13

        await notifier._persist_signal(
            session,
            account,
            slot="close",
            today="2026-12-03",
            targets={"600519": 0.0},
            prices={"600519": 1700.0},
            action="close",
            changed=True,
            bar_time="2026-12-02T15:00",
            details=details,
        )
        await session.commit()

        signals = await analytics.signals(session, account_id)
        assert len(signals) == 1
        signal = signals[0]
        assert signal.details["600519"]["name"] == "贵州茅台"
        assert signal.details["600519"]["pnl"] == 20_000.0
        assert signal.details["600519"]["holding_text"] == "13 天"

        # 兼容旧数据：历史落库动作为 flat、但明细确有平仓时，读取时纠正为平仓。
        signal_row = await session.scalar(
            select(SimulationSignal).where(SimulationSignal.simulation_id == account_id)
        )
        assert signal_row is not None
        signal_row.action = "flat"
        await session.commit()

        signals = await analytics.signals(session, account_id)
        assert signals[0].action == "close"
        assert signals[0].action_cn == "平仓"

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()
