"""回测发布、仿真执行、订单头寸、自动恢复与重新配置闭环。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.models import SimulationAccount, SimulationEquityPoint
from app.db.session import SessionFactory, init_db
from app.main import app
from app.services.market.auction import AuctionSnapshot, auction_service
from app.services.simulation import simulation_service
from app.services.simulation.engine import simulation_engine
from app.services.strategy.templates import TEMPLATES

BASE = "http://test/api/v1"
LONG_CODE = (
    "PARAMS = []\n\n"
    "def generate_signals(df, params):\n"
    "    return df['close'] * 0 + 1\n"
)


@pytest.fixture(autouse=True)
async def _database() -> None:
    await init_db()


@pytest.fixture(autouse=True)
def _fuyao_auction(monkeypatch: pytest.MonkeyPatch) -> None:
    timestamp = int(
        datetime(2026, 11, 16, 9, 25, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000
    )

    async def fake_fetch(symbols, *, stage="final", provider=None):
        del stage, provider
        return {
            str(symbol): AuctionSnapshot(
                symbol=str(symbol),
                thscode=f"{symbol}.{'SH' if str(symbol).startswith('6') else 'SZ'}",
                name=str(symbol),
                auction_price=10.0,
                auction_pct=1.0,
                auction_volume=100_000,
                auction_amount=1_000_000,
                auction_unmatched=100,
                auction_turnover_pct=0.1,
                auction_yesterday_ratio_pct=80.0,
                auction_volume_ratio=1.2,
                pre_close_price=9.9,
                open_price=10.0,
                last_price=10.0,
                float_market_cap=20_000_000_000,
                timestamp_ms=timestamp,
            )
            for symbol in symbols
        }

    auction_service.clear_cache()
    monkeypatch.setattr(auction_service, "fetch", fake_fetch)


@pytest.fixture
async def client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=120.0) as http:
        yield http


async def _run_ready(client: httpx.AsyncClient) -> tuple[dict, dict]:
    name = f"仿真长仓-{uuid.uuid4().hex[:8]}"
    created = await client.post(
        "/strategies",
        json={
            "name": name,
            "description": "仿真测试",
            "market": "a_share",
            "symbol": "000001",
            "period": "1d",
            "code": LONG_CODE,
        },
    )
    assert created.status_code == 201, created.text
    strategy = created.json()
    backtest = await client.post(
        "/backtests",
        json={
            "strategy_id": strategy["id"],
            "market": "a_share",
            "symbol": "000001",
            "period": "1d",
            "bars": 120,
            "initial_capital": 500_000,
            "engine": "fast",
        },
    )
    assert backtest.status_code == 200, backtest.text
    run = backtest.json()
    assert run["status"] == "success"
    assert run["strategy_version_no"] == 1
    return strategy, run


async def test_publish_run_ledger_and_reconfigure(client: httpx.AsyncClient) -> None:
    _, run = await _run_ready(client)
    published = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={
            "account_name": "长仓仿真账户",
            "notional_capital": 200_000,
            "params": {},
            "execution": {
                "poll_interval_seconds": 10,
                "snapshot_interval_seconds": 30,
                "history_bars": 120,
                "position_pct": 0.95,
                "allow_short": False,
            },
            "auto_start": False,
        },
    )
    assert published.status_code == 200, published.text
    account_id = published.json()["account"]["id"]
    assert published.json()["account"]["notional_capital"] == 200_000

    executed = await client.post(f"/runtime/simulations/{account_id}/run-once")
    assert executed.status_code == 200, executed.text
    account = executed.json()
    assert account["equity"] > 0
    assert account["position_count"] == 1
    assert account["order_count"] == 1
    assert account["signal_count"] == 1

    positions = (await client.get(f"/runtime/simulations/{account_id}/positions")).json()
    assert len(positions) == 1
    assert positions[0]["symbol"] == "000001"
    assert positions[0]["quantity"] > 0
    assert positions[0]["available_quantity"] == 0

    orders = (await client.get(f"/runtime/simulations/{account_id}/orders")).json()
    assert orders[0]["status"] == "filled"
    assert orders[0]["side"] == "buy"

    signals = (await client.get(f"/runtime/simulations/{account_id}/signals")).json()
    assert len(signals) == 1
    assert signals[0]["targets"] == {"000001": 1.0}
    assert signals[0]["prices"] == {"000001": 10.0}
    assert signals[0]["changed"] is True
    assert signals[0]["order_count"] == 1
    assert "auction:fuyao:final" in signals[0]["source"]

    pnl = (await client.get(f"/runtime/simulations/{account_id}/pnl")).json()
    assert pnl["account_id"] == account_id
    assert pnl["points"]
    assert pnl["gross_exposure"] > 0

    # 同名未变化信号不能重复下单。
    await client.post(f"/runtime/simulations/{account_id}/run-once")
    orders = (await client.get(f"/runtime/simulations/{account_id}/orders")).json()
    assert len(orders) == 1
    signals = (await client.get(f"/runtime/simulations/{account_id}/signals")).json()
    assert len(signals) == 1

    stopped = (await client.post(f"/runtime/simulations/{account_id}/stop")).json()
    assert stopped["status"] == "stopped"
    assert stopped["auto_start"] is False

    configured = await client.put(
        f"/runtime/simulations/{account_id}/configuration",
        json={
            "account_name": "长仓仿真账户-重置",
            "notional_capital": 300_000,
            "params": {"note": "重新设置"},
            "execution": {
                "poll_interval_seconds": 30,
                "snapshot_interval_seconds": 60,
                "history_bars": 150,
                "position_pct": 0.8,
            },
            "auto_start": False,
        },
    )
    assert configured.status_code == 200, configured.text
    fresh = configured.json()["account"]
    assert fresh["id"] != account_id
    assert fresh["notional_capital"] == 300_000
    assert configured.json()["superseded_id"] == account_id
    old = (await client.get(f"/runtime/simulations/{account_id}")).json()
    assert old["status"] == "superseded"
    assert old["order_count"] == 1
    assert old["signal_count"] == 1

    summary = (await client.get("/runtime/summary")).json()
    assert summary["total"] >= 1
    assert (await client.get("/runtime/live/status")).json()["available"] is False


async def test_auto_start_restores_accounts(client: httpx.AsyncClient) -> None:
    _, run = await _run_ready(client)
    response = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={
            "notional_capital": 100_000,
            "params": {},
            "execution": {"poll_interval_seconds": 10, "history_bars": 100},
            "auto_start": True,
        },
    )
    account_id = response.json()["account"]["id"]
    async with SessionFactory() as session:
        row = await session.scalar(
            select(SimulationAccount).where(SimulationAccount.id == account_id)
        )
        assert row is not None
        row.status = "stopped"
        row.auto_start = True
        await session.commit()
    restored = await simulation_service.restore_auto_start()
    assert restored >= 1
    account = (await client.get(f"/runtime/simulations/{account_id}")).json()
    assert account["status"] == "running"


async def test_external_scheduler_account_is_not_restored_or_polled(
    client: httpx.AsyncClient,
) -> None:
    _, run = await _run_ready(client)
    response = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={
            "notional_capital": 100_000,
            "params": {},
            "execution": {
                "poll_interval_seconds": 10,
                "history_bars": 100,
                "external_scheduler": True,
            },
            "auto_start": True,
        },
    )
    assert response.status_code == 200, response.text
    account_id = response.json()["account"]["id"]
    assert response.json()["account"]["execution"]["external_scheduler"] is True
    async with SessionFactory() as session:
        row = await session.get(SimulationAccount, account_id)
        assert row is not None
        row.status = "stopped"
        row.auto_start = True
        await session.commit()

    await simulation_service.restore_auto_start()
    account = (await client.get(f"/runtime/simulations/{account_id}")).json()
    assert account["status"] == "stopped"
    assert await simulation_service.tick() >= 0
    account = (await client.get(f"/runtime/simulations/{account_id}")).json()
    assert account["last_run_at"] is None


async def test_legacy_pnl_interval_is_migrated(client: httpx.AsyncClient) -> None:
    _, run = await _run_ready(client)
    response = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={
            "notional_capital": 100_000,
            "params": {},
            "execution": {
                "poll_interval_seconds": 60,
                "snapshot_interval_seconds": 300,
                "history_bars": 100,
            },
            "auto_start": False,
        },
    )
    account_id = response.json()["account"]["id"]
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        assert account is not None
        execution = dict(account.execution or {})
        execution.pop("pnl_interval_version", None)
        account.execution = execution
        await session.commit()
    assert await simulation_service.normalize_pnl_intervals() >= 1
    account = (await client.get(f"/runtime/simulations/{account_id}")).json()
    assert account["execution"]["snapshot_interval_seconds"] == (
        settings.simulation_pnl_refresh_seconds
    )


async def test_idle_pnl_refresh_is_throttled(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, run = await _run_ready(client)
    response = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={
            "notional_capital": 100_000,
            "params": {},
            "execution": {
                "poll_interval_seconds": 60,
                "snapshot_interval_seconds": 1800,
                "history_bars": 100,
            },
            "auto_start": False,
        },
    )
    account_id = response.json()["account"]["id"]
    await client.post(f"/runtime/simulations/{account_id}/run-once")

    async def fake_quotes(account, symbols, prices):
        del account, prices
        return {symbol: 10.0 for symbol in symbols}

    monkeypatch.setattr(simulation_engine, "_quotes", fake_quotes)
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        assert account is not None
        assert not await simulation_engine.mark_if_due(
            session,
            account,
            interval_seconds=1800,
        )
        latest = await session.scalar(
            select(SimulationEquityPoint)
            .where(SimulationEquityPoint.simulation_id == account_id)
            .order_by(SimulationEquityPoint.id.desc())
            .limit(1)
        )
        assert latest is not None
        latest.created_at = datetime.now() - timedelta(seconds=1801)
        await session.commit()

    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        assert account is not None
        assert await simulation_engine.mark_if_due(
            session,
            account,
            interval_seconds=1800,
        )
        await session.commit()


@pytest.mark.parametrize("template_key", list(TEMPLATES))
async def test_simulation_engine_supports_every_strategy_mode(template_key: str) -> None:
    template = TEMPLATES[template_key]
    portfolio = template_key in {"stock_follow", "etf_flow"}
    account = SimulationAccount(
        name=f"模板仿真-{template_key}",
        strategy_id=1,
        status="running",
        auto_start=True,
        strategy_version_no=1,
        code_snapshot=str(template["code"]),
        market=str(template["market"]),
        symbol=str(template["symbol"]),
        period=str(template["period"]),
        params={},
        execution={
            "symbols": ["600519", "000001"] if portfolio else [],
            "history_bars": 320,
            "position_pct": 0.95,
        },
        notional_capital=100_000,
        cash=100_000,
        equity=100_000,
    )
    plan = await simulation_engine.evaluate(account)
    assert plan.signal_time
    assert plan.targets
    assert all(-1.0 <= value <= 1.0 for value in plan.targets.values())


async def test_simulation_engine_supports_continuous_weights() -> None:
    code = (
        "PARAMS = []\n\n"
        "def generate_weights(df, params):\n"
        "    return df['close'] * 0 + 0.5\n"
    )
    account = SimulationAccount(
        name="连续权重仿真",
        strategy_id=1,
        status="running",
        auto_start=True,
        strategy_version_no=1,
        code_snapshot=code,
        market="a_share",
        symbol="000001",
        period="1d",
        params={},
        execution={"history_bars": 160, "position_pct": 0.8},
        notional_capital=100_000,
        cash=100_000,
        equity=100_000,
    )
    plan = await simulation_engine.evaluate(account)
    assert plan.targets == {"000001": 0.5}
