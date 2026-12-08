"""回测发布、仿真执行、订单头寸、自动恢复与重新配置闭环。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.core.cache import cache
from app.core.config import settings
from app.db.models import (
    SimulationAccount,
    SimulationEquityPoint,
    SimulationOrder,
    SimulationPosition,
    SimulationSignal,
)
from app.db.session import SessionFactory, init_db
from app.main import app
from app.schemas.market import MarketKey
from app.schemas.simulation import SimulationExecutionConfig
from app.services.market.auction import AuctionSnapshot, auction_service
from app.services.market.symbols import symbol_cache
from app.services.simulation import simulation_service
from app.services.simulation.engine import TargetPlan, simulation_engine
from app.services.simulation.signal_push import (
    SignalPushResult,
    SimulationSignalNotifier,
    _night_session_date,
    _slot_times,
    derive_action,
    format_signal_message,
    signal_notifier,
)
from app.services.strategy.templates import TEMPLATES

BASE = "http://test/api/v1"
LONG_CODE = (
    "PARAMS = []\n\n"
    "def generate_signals(df, params):\n"
    "    return df['close'] * 0 + 1\n"
)


@pytest.fixture(autouse=True)
async def _database(monkeypatch: pytest.MonkeyPatch) -> None:
    await init_db()
    # 单元测试不参与真实信号的定时推送，避免污染 data/signal_outbox。
    monkeypatch.setattr(settings, "simulation_signal_push_enabled", False)


@pytest.fixture(autouse=True)
def _fixed_symbol_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """标的名称来自本地 akshare 缓存，CI 没有缓存时会回落到目录名。

    信号文案测试只关心名称能稳定出现在消息里，因此固定 M0 的用户口径名称，
    避免本机缓存（豆粕连续）与内置目录（豆粕主连）造成环境差异。
    """
    names = {"M0": "豆粕连续"}
    monkeypatch.setattr(
        symbol_cache,
        "name_map",
        lambda market, symbols: {
            str(symbol): names.get(str(symbol), str(symbol)) for symbol in symbols
        },
    )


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


async def test_publish_defaults_to_half_hour_market_refresh(client: httpx.AsyncClient) -> None:
    _, run = await _run_ready(client)
    response = await client.post(
        f"/backtests/{run['run_id']}/publish-simulation",
        json={"notional_capital": 100_000, "params": {}, "auto_start": False},
    )
    assert response.status_code == 200
    execution = response.json()["account"]["execution"]
    assert execution["poll_interval_seconds"] == settings.simulation_market_refresh_seconds == 1800
    assert execution["snapshot_interval_seconds"] == settings.simulation_pnl_refresh_seconds


async def test_scheduled_run_invalidates_quote_cache_but_keeps_kline() -> None:
    account = SimulationAccount(
        name="刷新缓存测试",
        strategy_id=1,
        status="running",
        auto_start=True,
        strategy_version_no=1,
        code_snapshot=LONG_CODE,
        market="a_share",
        symbol="600519",
        period="1d",
        params={},
        execution={"symbols": [], "history_bars": 100},
        notional_capital=100_000,
        cash=100_000,
        equity=100_000,
    )
    quote_key = "test:simulation:stale-quote"
    kline_key = "test:simulation:stale-kline"
    cache.set(quote_key, "stale", 120, tags={"quote:a_share:600519"})
    cache.set(kline_key, "stale", 120, tags={"dataset:a_share:600519:1d:qfq"})
    assert cache.get(quote_key) == "stale"
    assert await simulation_engine.refresh_market_data(account) >= 1
    # 快照必须失效，K 线缓存要保留：K 线页与仿真共用 dataset 标签，
    # 每轮 tick 都清会让页面每次都冷启动回源。
    assert cache.get(quote_key) is None
    assert cache.get(kline_key) == "stale"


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


def test_signal_message_contains_only_decision_fields() -> None:
    message = format_signal_message(
        title="测试策略",
        account_name="测试策略 · 仿真",
        strategy_name="测试策略",
        market=MarketKey.FUTURES,
        slot="close",
        signal_date="2026-11-24",
        rows=[
            {
                "symbol": "M0",
                "name": "豆粕连续",
                "target": 0,
                "previous_target": 0,
                "action": "flat",
                "price": 3122.0,
                "position": 0.0,
            }
        ],
        equity=10_000,
        note=(
            "日盘收盘信号于下一交易日开盘执行；"
            "今日日线尚未入库，本次基于 2026-11-23 的收盘数据；"
            "数据更新后仿真会按新目标自动调仓"
        ),
    )
    assert message == (
        "【测试策略 · 收盘】2026-11-24\n"
        "M0 豆粕连续：空仓\n"
        "\n"
        "总资产 10,000.00\n"
        "注意：今日日线尚未入库，本次基于 2026-11-23 的收盘数据；"
        "数据更新后仿真会按新目标自动调仓"
    )


def test_signal_message_compacts_actionable_target() -> None:
    message = format_signal_message(
        title="集合竞价",
        account_name="集合竞价 · 仿真",
        strategy_name="集合竞价",
        market=MarketKey.A_SHARE,
        slot="morning",
        signal_date="2026-11-24",
        rows=[
            {
                "symbol": "600930",
                "name": "华电新能",
                "target": 1,
                "previous_target": 0,
                "action": "open_long",
                "price": 4.12,
                "weight": 1.0,
                "position": 0.0,
            }
        ],
        equity=1_000_000,
    )
    assert message == (
        "【集合竞价 · 早盘】2026-11-24\n"
        "600930 华电新能：开多｜仓位 100.00%｜价格 4.12\n"
        "\n"
        "总资产 1,000,000.00"
    )


def test_signal_action_semantics() -> None:
    assert derive_action(0, 1) == "open_long"
    assert derive_action(-1, 1) == "open_long"
    assert derive_action(0, -1) == "open_short"
    assert derive_action(1, 0) == "close"
    assert derive_action(-1, 0) == "close"
    assert derive_action(1, 1) == "hold"
    assert derive_action(0, 0) == "flat"
    now = datetime(2026, 11, 17, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert (
        SimulationSignalNotifier._due_slot({}, now, dt_time(8, 55), dt_time(15, 5))
        is None
    )
    assert (
        SimulationSignalNotifier._due_slot(
            {},
            datetime(2026, 11, 17, 9, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
            dt_time(8, 55),
            dt_time(15, 5),
        )
        == "morning"
    )


def test_futures_defaults_and_account_time_overrides() -> None:
    morning, close, night = _slot_times({}, MarketKey.FUTURES, "M0")
    assert (morning, close, night) == (dt_time(8, 55), dt_time(14, 50), dt_time(22, 50))

    morning, close, night = _slot_times(
        {"signal_push_close": "14:45", "signal_push_night": "22:45"},
        MarketKey.FUTURES,
        "M0",
    )
    assert (morning, close, night) == (dt_time(8, 55), dt_time(14, 45), dt_time(22, 45))

    morning, close, night = _slot_times({}, MarketKey.A_SHARE, "000001")
    assert (morning, close, night) == (dt_time(8, 55), dt_time(15, 5), None)


def test_futures_night_due_window_respects_product_session() -> None:
    now = datetime(2026, 11, 23, 22, 50, 5, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert (
        SimulationSignalNotifier._due_slot(
            {},
            now,
            dt_time(8, 55),
            dt_time(14, 50),
            dt_time(22, 50),
            "2026-11-24",
        )
        == "night"
    )

    assert (
        SimulationSignalNotifier._due_slot(
            {},
            now,
            dt_time(8, 55),
            dt_time(14, 50),
            None,
            "2026-11-24",
        )
        is None
    )


def test_futures_night_session_date_tracks_the_trading_day() -> None:
    zone = ZoneInfo("Asia/Shanghai")

    assert (
        _night_session_date(
            MarketKey.FUTURES,
            datetime(2026, 11, 23, 22, 50, tzinfo=zone),
        )
        == "2026-11-24"
    )
    assert (
        _night_session_date(
            MarketKey.FUTURES,
            datetime(2026, 11, 24, 0, 50, tzinfo=zone),
        )
        == "2026-11-24"
    )
    assert (
        _night_session_date(
            MarketKey.FUTURES,
            datetime(2026, 11, 27, 22, 50, tzinfo=zone),
        )
        is None
    )
    assert (
        _night_session_date(
            MarketKey.FUTURES,
            datetime(2026, 11, 28, 0, 50, tzinfo=zone),
        )
        is None
    )


def test_signal_execution_config_accepts_independent_night_override() -> None:
    execution = SimulationExecutionConfig(signal_push_night="22:45")

    assert execution.signal_push_night == "22:45"


async def test_push_signal_api_accepts_night_slot(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_push_account(
        account_id: int,
        slot: str,
        *,
        force: bool,
        evaluate: bool,
    ) -> SignalPushResult:
        assert (account_id, slot, force, evaluate) == (7, "night", True, True)
        return SignalPushResult(
            account_id=account_id,
            slot="night",
            action="hold",
            action_cn="持有不动",
            message="夜盘测试信号",
            reason="sent",
            dispatched=True,
        )

    monkeypatch.setattr(signal_notifier, "push_account", fake_push_account)
    response = await client.post(
        "/runtime/simulations/7/push-signal",
        params={"slot": "night"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["slot"] == "night"
    assert response.json()["message"] == "夜盘测试信号"


async def test_auto_signal_skips_unchanged_target_but_manual_push_resends(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    await init_db()
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)
    monkeypatch.setattr(
        "app.services.simulation.signal_push.is_trading_day",
        lambda *args, **kwargs: True,
    )
    deliveries: list[str] = []

    async def fake_deliver(message: str, *, account_id: int = 0):
        deliveries.append(message)
        return (
            [{"channel": "wecom", "enabled": True, "sent": True, "error": ""}],
            "sent",
        )

    async def fake_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 3105.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_deliver", fake_deliver)
    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_prices)
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"去重信号-{uuid.uuid4().hex[:6]} · 仿真",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="M0",
            period="1d",
            params={},
            execution={
                "symbols": [],
                "history_bars": 100,
                "position_pct": 0.95,
                "signal_push": {
                    "last_close": {
                        "date": "2026-11-24",
                        "at": "2026-11-24T14:50:00+08:00",
                        "targets": {"M0": -1},
                        "actions": {"M0": "hold"},
                        "prices": {"M0": 3105.0},
                        "bar": "2026-11-24T00:00",
                        "action": "hold",
                        "saved_path": "old.txt",
                        "reason": "sent",
                    }
                },
            },
            notional_capital=10_000,
            cash=10_000,
            equity=10_000,
            last_targets={"M0": -1.0},
            last_market_time="2026-11-24T00:00",
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

    unchanged = await signal_notifier.push_account(
        account_id,
        "close",
        force=False,
        evaluate=False,
    )
    assert unchanged.reason == "unchanged"
    assert unchanged.dispatched is False
    assert deliveries == []

    manual = await signal_notifier.push_account(
        account_id,
        "close",
        force=True,
        evaluate=False,
    )
    assert manual.dispatched is True
    assert len(deliveries) == 1
    assert "M0 豆粕连续：持有｜仓位 100.00%（空）｜价格 3,105" in deliveries[0]

    cross_slot_duplicate = await signal_notifier.push_account(
        account_id,
        "night",
        force=False,
        evaluate=False,
    )
    assert cross_slot_duplicate.reason == "unchanged"
    assert len(deliveries) == 1

    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        assert account is not None
        account.last_targets = {"M0": 1.0}
        await session.commit()
    changed = await signal_notifier.push_account(
        account_id,
        "morning",
        force=False,
        evaluate=False,
    )
    assert changed.reason == "sent"
    assert len(deliveries) == 2
    assert "M0 豆粕连续：开多｜仓位 100.00%｜价格 3,105" in deliveries[-1]

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()


async def test_manual_signal_push_refreshes_hourly_pnl_snapshot(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)
    monkeypatch.setattr(
        "app.services.simulation.signal_push.is_trading_day",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        "app.services.simulation.analytics.is_trading_day",
        lambda *args, **kwargs: True,
    )

    async def fake_deliver(message: str, *, account_id: int = 0):
        del message, account_id
        return (
            [{"channel": "local", "enabled": True, "sent": True, "error": ""}],
            "sent",
        )

    async def fake_quotes(account, symbols, fallback):
        del account, fallback
        return {symbol: 12.0 for symbol in symbols}

    async def fake_reference_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 12.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_deliver", fake_deliver)
    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_reference_prices)
    monkeypatch.setattr(simulation_engine, "_quotes", fake_quotes)

    started_at = datetime.now()
    old_snapshot_time = (started_at - timedelta(hours=1)).isoformat(timespec="seconds")
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"补发刷新损益-{uuid.uuid4().hex[:6]} · 仿真",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="a_share",
            symbol="600000",
            period="1d",
            params={},
            execution={"symbols": [], "history_bars": 100, "position_pct": 0.1},
            notional_capital=10_000,
            cash=9_000,
            equity=10_000,
            position_value=1_000,
            last_targets={"600000": 1.0},
            last_market_time="2026-11-24T00:00",
        )
        session.add(account)
        await session.flush()
        session.add_all(
            [
                SimulationPosition(
                    simulation_id=account.id,
                    symbol="600000",
                    name="浦发银行",
                    quantity=100,
                    avg_price=10,
                    last_price=10,
                    market_value=1_000,
                    unrealized_pnl=0,
                    opened_at=started_at - timedelta(days=2),
                ),
                SimulationEquityPoint(
                    simulation_id=account.id,
                    time=old_snapshot_time,
                    cash=9_000,
                    equity=10_000,
                    position_value=1_000,
                    margin_used=0,
                    realized_pnl=0,
                    unrealized_pnl=0,
                    total_fees=0,
                    exposure=0.1,
                ),
            ]
        )
        await session.commit()
        account_id = account.id

    result = await signal_notifier.push_account(
        account_id,
        "close",
        force=True,
        evaluate=False,
    )
    assert result.dispatched is True

    response = await client.get(
        f"/runtime/simulations/{account_id}/pnl",
        params={"interval": "hourly"},
    )
    assert response.status_code == 200, response.text
    points = response.json()["points"]
    assert points[-1]["equity"] == 10_200
    assert datetime.fromisoformat(points[-1]["time"]) >= started_at.replace(
        minute=0,
        second=0,
        microsecond=0,
    )

    async with SessionFactory() as session:
        order_count = len(
            (
                await session.execute(
                    select(SimulationOrder).where(
                        SimulationOrder.simulation_id == account_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert order_count == 0

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()


async def test_close_signal_can_always_push_unchanged_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    await init_db()
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)
    monkeypatch.setattr(
        "app.services.simulation.signal_push.is_trading_day",
        lambda *args, **kwargs: True,
    )
    deliveries: list[str] = []

    async def fake_deliver(message: str, *, account_id: int = 0):
        deliveries.append(message)
        return (
            [{"channel": "wecom", "enabled": True, "sent": True, "error": ""}],
            "sent",
        )

    async def fake_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 3105.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_deliver", fake_deliver)
    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_prices)
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"尾盘必发-{uuid.uuid4().hex[:6]} · 仿真",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="M0",
            period="1d",
            params={},
            execution={
                "symbols": [],
                "history_bars": 100,
                "position_pct": 0.95,
                "signal_push_close_always": True,
                "signal_push": {
                    "last_close": {
                        "date": "2026-11-24",
                        "at": "2026-11-24T14:50:00+08:00",
                        "targets": {"M0": -1},
                        "actions": {"M0": "hold"},
                        "prices": {"M0": 3105.0},
                        "bar": "2026-11-24T00:00",
                        "action": "hold",
                        "saved_path": "old.txt",
                        "reason": "sent",
                    }
                },
            },
            notional_capital=10_000,
            cash=10_000,
            equity=10_000,
            last_targets={"M0": -1.0},
            last_market_time="2026-11-24T00:00",
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

    result = await signal_notifier.push_account(
        account_id,
        "close",
        force=False,
        evaluate=False,
    )

    assert result.reason == "sent"
    assert result.dispatched is True
    assert len(deliveries) == 1
    assert "M0 豆粕连续：持有｜仓位 100.00%（空）｜价格 3,105" in deliveries[0]

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()


async def test_night_signal_can_always_push_unchanged_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    await init_db()
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)
    monkeypatch.setattr(
        "app.services.simulation.signal_push.is_trading_day",
        lambda *args, **kwargs: True,
    )
    deliveries: list[str] = []

    async def fake_deliver(message: str, *, account_id: int = 0):
        deliveries.append(message)
        return (
            [{"channel": "wecom", "enabled": True, "sent": True, "error": ""}],
            "sent",
        )

    async def fake_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 3105.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_deliver", fake_deliver)
    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_prices)
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"夜盘必发-{uuid.uuid4().hex[:6]} · 仿真",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="M0",
            period="1d",
            params={},
            execution={
                "symbols": [],
                "history_bars": 100,
                "position_pct": 0.95,
                "signal_push_night_always": True,
                "signal_push": {
                    "last_night": {
                        "date": "2026-11-24",
                        "at": "2026-11-24T22:50:00+08:00",
                        "targets": {"M0": -1},
                        "actions": {"M0": "hold"},
                        "prices": {"M0": 3105.0},
                        "bar": "2026-11-24T00:00",
                        "action": "hold",
                        "saved_path": "old.txt",
                        "reason": "sent",
                    }
                },
            },
            notional_capital=10_000,
            cash=10_000,
            equity=10_000,
            last_targets={"M0": -1.0},
            last_market_time="2026-11-24T00:00",
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

    result = await signal_notifier.push_account(
        account_id,
        "night",
        force=False,
        evaluate=False,
    )

    assert result.reason == "sent"
    assert result.dispatched is True
    assert len(deliveries) == 1
    assert "M0 豆粕连续：持有｜仓位 100.00%（空）｜价格 3,105" in deliveries[0]

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()


async def test_futures_margin_sizing_opens_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await init_db()

    async def fake_quotes(account, symbols, fallback):
        del account, fallback
        return {symbol: 3100.0 for symbol in symbols}

    monkeypatch.setattr(simulation_engine, "_quotes", fake_quotes)
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"豆粕保证金仿真-{uuid.uuid4().hex[:6]}",
            status="stopped",
            auto_start=False,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="M0",
            period="1d",
            params={},
            execution={
                "symbols": [],
                "history_bars": 100,
                "position_pct": 0.95,
                "allow_short": True,
                "contract_multiplier": 10.0,
                "margin_rate": 0.07,
                "tick_size": 1.0,
                "lot_size": 1,
            },
            notional_capital=10_000,
            cash=10_000,
            equity=10_000,
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)

        plan = TargetPlan(
            targets={"M0": 1.0},
            prices={"M0": 3100.0},
            signal_time="2026-11-17T09:00",
            market_time="2026-11-17T09:00",
            source="test",
        )
        orders = await simulation_engine.execute(session, account, plan)
        await session.commit()

        assert orders
        assert orders[0].status == "filled"
        assert orders[0].quantity > 0
        position = await session.scalar(
            select(SimulationPosition).where(
                SimulationPosition.simulation_id == account.id
            )
        )
        assert position is not None
        assert position.quantity > 0
        assert account.margin_used > 0

        await session.delete(account)
        await session.commit()


async def test_portfolio_signal_push_only_lists_active_targets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """组合账户的候选池有几百只 0 目标，推送只应有实际目标/持仓的标的。"""
    await init_db()
    monkeypatch.setattr(settings, "notify_enabled", False)
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)

    async def fake_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 10.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_prices)

    async with SessionFactory() as session:
        active_account = SimulationAccount(
            name=f"组合信号-{uuid.uuid4().hex[:6]}",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="a_share",
            symbol="LS_MOM3",
            period="1d",
            params={},
            execution={"symbols": ["300001", "300002", "300003"], "history_bars": 100},
            notional_capital=1_000_000,
            cash=1_000_000,
            equity=1_000_000,
            last_targets={"300001": 0.2, "300002": 0.0, "300003": 0.0},
            last_market_time="2026-11-19T00:00",
        )
        empty_account = SimulationAccount(
            name=f"组合空仓-{uuid.uuid4().hex[:6]}",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="a_share",
            symbol="LS_MOM3",
            period="1d",
            params={},
            execution={"symbols": ["300001", "300002", "300003"], "history_bars": 100},
            notional_capital=1_000_000,
            cash=1_000_000,
            equity=1_000_000,
            last_targets={"300001": 0.0, "300002": 0.0, "300003": 0.0},
            last_market_time="2026-11-19T00:00",
        )
        session.add_all([active_account, empty_account])
        await session.commit()
        await session.refresh(active_account)
        await session.refresh(empty_account)
        active_id = active_account.id
        empty_id = empty_account.id

        active = await signal_notifier.push_account(
            active_id, "close", force=True, evaluate=False
        )
        assert "300001" in active.message
        assert "300002" not in active.message
        assert "300003" not in active.message
        assert active.action in {"open_long", "hold"}

        empty = await signal_notifier.push_account(
            empty_id, "close", force=True, evaluate=False
        )
        assert "无符合条件的标的" in empty.message
        assert "300001" not in empty.message
        assert empty.action == "flat"

    async with SessionFactory() as cleanup:
        for account_id in (active_id, empty_id):
            row = await cleanup.get(SimulationAccount, account_id)
            if row is not None:
                await cleanup.delete(row)
        await cleanup.commit()


async def test_morning_close_and_night_signal_push(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    await init_db()
    monkeypatch.setattr(settings, "notify_enabled", False)
    monkeypatch.setattr(settings, "simulation_signal_outbox", tmp_path)

    async def fake_prices(market, symbols, fallback):
        del market, fallback
        return {symbol: 3105.0 for symbol in symbols}

    monkeypatch.setattr(signal_notifier, "_reference_prices", fake_prices)
    async with SessionFactory() as session:
        account = SimulationAccount(
            name=f"豆粕信号推送-{uuid.uuid4().hex[:6]} · 仿真",
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="",
            market="futures",
            symbol="M0",
            period="1d",
            params={},
            execution={"symbols": [], "history_bars": 100, "position_pct": 0.95},
            notional_capital=10_000,
            cash=10_000,
            equity=10_000,
            last_targets={"M0": -1.0},
            last_market_time="2026-11-16T00:00",
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

        morning = await signal_notifier.push_account(
            account_id, "morning", force=True, evaluate=False
        )
        assert morning.action == "open_short"
        assert "· 早盘】" in morning.message
        assert "开空" in morning.message
        assert "M0 " in morning.message
        assert morning.saved_path
        assert Path(morning.saved_path).exists()

        close = await signal_notifier.push_account(
            account_id, "close", force=True, evaluate=False
        )
        assert close.action == "hold"
        assert "· 收盘】" in close.message
        assert "持有｜仓位 100.00%（空）" in close.message

        night = await signal_notifier.push_account(
            account_id, "night", force=True, evaluate=False
        )
        assert night.action == "hold"
        assert "· 夜盘】" in night.message
        assert "持有｜仓位 100.00%（空）" in night.message

        rows = list(
            (
                await session.execute(
                    select(SimulationSignal)
                    .where(SimulationSignal.simulation_id == account_id)
                    .order_by(SimulationSignal.id)
                )
            )
            .scalars()
            .all()
        )
        assert [row.slot for row in rows] == ["morning", "close", "night"]
        assert [row.action for row in rows] == ["open_short", "hold", "hold"]

    async with SessionFactory() as cleanup:
        row = await cleanup.get(SimulationAccount, account_id)
        if row is not None:
            await cleanup.delete(row)
            await cleanup.commit()
