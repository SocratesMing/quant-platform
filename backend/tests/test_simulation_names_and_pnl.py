from __future__ import annotations

import uuid

import pytest

from app.db.models import (
    SimulationAccount,
    SimulationEquityPoint,
    SimulationOrder,
    SimulationPosition,
)
from app.db.session import SessionFactory, init_db
from app.schemas.market import MarketKey
from app.services.simulation import analytics
from app.services.simulation.engine import PaperInstrument, simulation_engine


def _account(name: str, symbol: str = "600930") -> SimulationAccount:
    return SimulationAccount(
        name=name,
        status="running",
        auto_start=True,
        strategy_version_no=1,
        code_snapshot="",
        market="a_share",
        symbol=symbol,
        period="1d",
        params={},
        execution={"symbols": [], "history_bars": 100},
        notional_capital=1_000_000,
        cash=1_000_000,
        equity=1_000_000,
        last_targets={},
    )


async def test_stored_symbol_placeholder_names_are_resolved_for_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await init_db()

    class Names:
        @staticmethod
        def name_map(market: MarketKey, symbols: list[str]) -> dict[str, str]:
            assert market is MarketKey.A_SHARE
            assert symbols == ["600930"]
            return {"600930": "华电新能"}

    monkeypatch.setattr(analytics, "symbol_cache", Names(), raising=False)
    async with SessionFactory() as session:
        account = _account(f"名称修复-{uuid.uuid4().hex[:8]}")
        session.add(account)
        await session.flush()
        session.add(
            SimulationPosition(
                simulation_id=account.id,
                symbol="600930",
                name="600930",
                quantity=100,
                available_quantity=100,
                avg_price=4.0,
                last_price=4.1,
                market_value=410,
            )
        )
        session.add(
            SimulationOrder(
                simulation_id=account.id,
                order_ref=f"TEST-{uuid.uuid4().hex[:12]}",
                symbol="600930",
                name="600930",
                side="buy",
                quantity=100,
                status="filled",
                requested_price=4.0,
                fill_price=4.0,
                signal_time="2026-11-25T09:30:00+08:00",
            )
        )
        await session.commit()
        account_id = account.id

        positions = await analytics.positions(session, account_id)
        orders = await analytics.orders(session, account_id)

        assert positions[0].name == "华电新能"
        assert orders[0].name == "华电新能"

    async with SessionFactory() as cleanup:
        account = await cleanup.get(SimulationAccount, account_id)
        if account is not None:
            await cleanup.delete(account)
            await cleanup.commit()


async def test_new_position_uses_display_name_from_execution() -> None:
    await init_db()
    instrument = PaperInstrument(
        market=MarketKey.A_SHARE,
        multiplier=1,
        margin_rate=0,
        lot_size=100,
        tick_size=0.01,
        commission_rate=0,
        min_commission=0,
        stamp_duty=0,
        commission_per_lot=0,
        close_today_commission_rate=0,
    )
    async with SessionFactory() as session:
        account = _account(f"建仓名称-{uuid.uuid4().hex[:8]}")
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

        position, _ = await simulation_engine._apply_fill(
            session,
            account,
            None,
            "600930",
            100,
            4.12,
            0,
            instrument,
            "2026-11-25",
            name="华电新能",
        )
        await session.commit()

        assert position is not None
        assert position.name == "华电新能"

    async with SessionFactory() as cleanup:
        account = await cleanup.get(SimulationAccount, account_id)
        if account is not None:
            await cleanup.delete(account)
            await cleanup.commit()


@pytest.mark.parametrize(
    ("interval", "expected"),
    [
        (
            None,
            [
                ("2026-11-26T15:00:00+08:00", 101_000.0),
                ("2026-11-27T10:20:00+08:00", 104_000.0),
            ],
        ),
        (
            "hourly",
            [
                ("2026-11-26T15:00:00+08:00", 101_000.0),
                ("2026-11-27T09:55:00+08:00", 103_000.0),
                ("2026-11-27T10:20:00+08:00", 104_000.0),
            ],
        ),
    ],
)
async def test_pnl_intervals_keep_last_trading_point_and_drop_weekends(
    interval: str | None,
    expected: list[tuple[str, float]],
) -> None:
    await init_db()
    async with SessionFactory() as session:
        account = _account(f"损益粒度-{uuid.uuid4().hex[:8]}")
        session.add(account)
        await session.flush()
        snapshots = [
            ("2026-11-26T15:00:00+08:00", 101_000.0),
            ("2026-11-27T09:40:00+08:00", 102_000.0),
            ("2026-11-27T09:55:00+08:00", 103_000.0),
            ("2026-11-27T10:20:00+08:00", 104_000.0),
            ("2026-11-28T10:00:00+08:00", 999_000.0),
        ]
        for stamp, equity in snapshots:
            session.add(
                SimulationEquityPoint(
                    simulation_id=account.id,
                    time=stamp,
                    cash=equity,
                    equity=equity,
                    position_value=0,
                    margin_used=0,
                    realized_pnl=0,
                    unrealized_pnl=0,
                    total_fees=0,
                    exposure=0,
                )
            )
        await session.commit()
        account_id = account.id

        kwargs = {"interval": interval} if interval is not None else {}
        pnl = await analytics.pnl_analysis(session, account_id, **kwargs)

        assert [(point.time, point.equity) for point in pnl.points] == expected
        assert pnl.start == expected[0][0]
        assert pnl.end == expected[-1][0]

    async with SessionFactory() as cleanup:
        account = await cleanup.get(SimulationAccount, account_id)
        if account is not None:
            await cleanup.delete(account)
            await cleanup.commit()
