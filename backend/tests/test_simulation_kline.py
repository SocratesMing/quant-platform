"""仿真运行品种 K 线与买卖点（价格与量）接口测试。"""

from __future__ import annotations

import uuid
from datetime import datetime

import httpx
import pytest

from app.db.models import SimulationAccount, SimulationOrder, SimulationPosition
from app.db.session import SessionFactory, init_db
from app.main import app
from app.schemas.market import KlineBar, KlineResponse, MarketKey, Period
from app.services.market.service import market_service


@pytest.fixture
async def client():
    await init_db()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as ac:
        yield ac


async def test_simulation_kline_returns_bars_and_trade_markers_with_price_and_quantity(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """期货单标的仿真：返回品种 K 线与成交买卖点（价格、手数、对齐后的 K 线时间）。"""
    captured: list[dict[str, object]] = []

    async def fake_kline(
        market,
        symbol,
        period=Period.D1,
        limit=None,
        start=None,
        end=None,
        adjust="none",
        *,
        allow_simulated=True,
        allow_local=False,
    ) -> KlineResponse:
        del start, end, allow_simulated
        captured.append(
            {
                "market": MarketKey(market),
                "symbol": symbol,
                "period": Period(period),
                "limit": limit,
                "adjust": adjust,
                "allow_local": allow_local,
            }
        )
        return KlineResponse(
            market=MarketKey(market),
            symbol=symbol,
            name="生猪连续",
            period=Period(period),
            adjust=adjust,
            source="local:parquet",
            bars=[
                KlineBar(
                    time="2026-11-25T00:00",
                    open=9510.0,
                    high=9560.0,
                    low=9480.0,
                    close=9520.0,
                    volume=12000,
                ),
                KlineBar(
                    time="2026-11-26T00:00",
                    open=9500.0,
                    high=9530.0,
                    low=9460.0,
                    close=9495.0,
                    volume=14500,
                ),
            ],
        )

    monkeypatch.setattr(market_service, "kline", fake_kline)

    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"生猪K线测试-{uuid.uuid4().hex[:6]}",
            status="running",
            auto_start=False,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="LH0",
            period="1d",
            params={},
            execution={"symbols": []},
            notional_capital=250_000,
            cash=249_985,
            equity=249_905,
            last_targets={"LH0": -1.0},
        )
        session.add(account)
        await session.flush()
        session.add(
            SimulationPosition(
                simulation_id=account.id,
                symbol="LH0",
                name="生猪连续",
                quantity=-1.0,
                available_quantity=-1.0,
                avg_price=9490.0,
                last_price=9495.0,
                market_value=-151_920.0,
                unrealized_pnl=-80.0,
            )
        )
        session.add_all(
            [
                SimulationOrder(
                    simulation_id=account.id,
                    order_ref=f"SIM-{uuid.uuid4().hex[:8]}",
                    symbol="LH0",
                    name="生猪连续",
                    side="sell",
                    quantity=1.0,
                    status="filled",
                    target_weight=-1.0,
                    requested_price=9495.0,
                    fill_price=9490.0,
                    notional=151_840.0,
                    fee=15.0,
                    signal_time="2026-11-26T00:00",
                    reason="目标权重 -1.0000",
                    created_at=datetime(2026, 11, 26, 16, 51, 12),
                ),
                SimulationOrder(
                    simulation_id=account.id,
                    order_ref=f"SIM-{uuid.uuid4().hex[:8]}",
                    symbol="LH0",
                    name="生猪连续",
                    side="buy",
                    quantity=1.0,
                    status="rejected",
                    target_weight=1.0,
                    requested_price=9520.0,
                    fill_price=0.0,
                    signal_time="2026-11-25T00:00",
                    reason="拒绝订单不应画在K线上",
                    created_at=datetime(2026, 11, 25, 16, 51, 12),
                ),
            ]
        )
        await session.commit()
        account_id = account.id

    try:
        res = await client.get(f"/runtime/simulations/{account_id}/kline")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["symbol"] == "LH0"
        assert body["name"] == "生猪连续"
        assert body["source"] == "local:parquet"
        assert len(body["bars"]) == 2
        assert captured[0]["allow_local"] is True
        assert [item["symbol"] for item in body["symbols"]] == ["LH0"]
        assert body["symbols"][0]["order_count"] == 1
        assert body["symbols"][0]["position_quantity"] == -1.0

        # 仅返回已成交订单，含价格、数量、单位与对齐后的 K 线时间
        assert len(body["markers"]) == 1
        marker = body["markers"][0]
        assert marker["side"] == "sell"
        assert marker["price"] == 9490.0
        assert marker["quantity"] == 1.0
        assert marker["unit"] == "手"
        assert marker["time"] == "2026-11-26T00:00"
    finally:
        async with SessionFactory() as cleanup:
            row = await cleanup.get(SimulationAccount, account_id)
            if row is not None:
                await cleanup.delete(row)
                await cleanup.commit()


async def test_simulation_kline_aligns_portfolio_intraday_order_time_to_daily_bar(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """多标的组合仿真：跳过组合别名，并将盘中/竞价信号时间对齐到对应日线。"""

    async def fake_kline(
        market,
        symbol,
        period=Period.D1,
        limit=None,
        start=None,
        end=None,
        adjust="none",
        *,
        allow_simulated=True,
        allow_local=False,
    ) -> KlineResponse:
        del limit, start, end, allow_simulated, allow_local
        return KlineResponse(
            market=MarketKey(market),
            symbol=symbol,
            name="华电新能",
            period=Period(period),
            adjust=adjust,
            source="local:parquet",
            bars=[
                KlineBar(
                    time="2026-11-23T00:00",
                    open=4.10,
                    high=4.22,
                    low=4.08,
                    close=4.19,
                    volume=500000,
                ),
                KlineBar(
                    time="2026-11-24T00:00",
                    open=4.19,
                    high=4.30,
                    low=4.15,
                    close=4.25,
                    volume=620000,
                ),
            ],
        )

    monkeypatch.setattr(market_service, "kline", fake_kline)

    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"组合K线测试-{uuid.uuid4().hex[:6]}",
            status="running",
            auto_start=False,
            strategy_version_no=1,
            code_snapshot="",
            market="a_share",
            symbol="SECTOR_FLOW_TOP5",
            period="1d",
            params={},
            execution={"symbols": ["600930", "600483"]},
            notional_capital=1_000_000,
            cash=800_000,
            equity=1_000_000,
            last_targets={"600930": 0.2},
        )
        session.add(account)
        await session.flush()
        session.add(
            SimulationPosition(
                simulation_id=account.id,
                symbol="600930",
                name="华电新能",
                quantity=46100.0,
                available_quantity=46100.0,
                avg_price=4.12,
                last_price=4.25,
                market_value=195_925.0,
                unrealized_pnl=5993.0,
            )
        )
        session.add(
            SimulationOrder(
                simulation_id=account.id,
                order_ref=f"SIM-{uuid.uuid4().hex[:8]}",
                symbol="600930",
                name="华电新能",
                side="buy",
                quantity=46100.0,
                status="filled",
                target_weight=0.2,
                requested_price=4.12,
                fill_price=4.12,
                notional=189_932.0,
                fee=56.98,
                signal_time="2026-11-23T09:26:00+08:00",
                reason="集合竞价买入",
                created_at=datetime(2026, 11, 23, 9, 26, 0),
            )
        )
        await session.commit()
        account_id = account.id

    try:
        res = await client.get(f"/runtime/simulations/{account_id}/kline")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["symbol"] == "600930"
        assert "SECTOR_FLOW_TOP5" not in [item["symbol"] for item in body["symbols"]]
        assert len(body["markers"]) == 1
        marker = body["markers"][0]
        assert marker["side"] == "buy"
        assert marker["price"] == 4.12
        assert marker["quantity"] == 46100.0
        assert marker["unit"] == "股"
        assert marker["time"] == "2026-11-23T00:00"
        assert marker["signal_time"] == "2026-11-23T09:26:00+08:00"
    finally:
        async with SessionFactory() as cleanup:
            row = await cleanup.get(SimulationAccount, account_id)
            if row is not None:
                await cleanup.delete(row)
                await cleanup.commit()
