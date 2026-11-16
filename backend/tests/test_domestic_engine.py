from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest

from app.core.config import settings
from app.schemas.market import KlineBar, KlineResponse, MarketKey, Period
from app.services.backtest import loader as loader_module
from app.services.backtest.engine import BacktestConfig, DomesticEventEngine
from app.services.backtest.instruments import InstrumentSpecError, resolve_instrument
from app.services.backtest.loader import load_bars
from app.services.market.base import MarketDataError
from app.services.market.catalog import MARKET_INFO
from app.services.market.local_source import LocalStoreAdapter
from app.services.market.store import LocalDataStore


def frame_from_prices(
    rows: list[tuple[datetime, float, float]],
) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "time": stamp.isoformat(timespec="minutes"),
                "open": open_price,
                "high": max(open_price, close_price) + 0.1,
                "low": min(open_price, close_price) - 0.1,
                "close": close_price,
                "volume": 100_000,
                "amount": 0.0,
                "open_interest": 0.0,
            }
            for stamp, open_price, close_price in rows
        ]
    )


def test_a_share_uses_lots_t_plus_one_and_sell_stamp_duty() -> None:
    start = datetime(2026, 1, 5, 9, 30)
    frame = frame_from_prices(
        [
            (start, 10.0, 10.0),
            (start + timedelta(days=1), 10.0, 10.5),
            (start + timedelta(days=2), 11.0, 11.0),
        ]
    )
    signals = pd.Series([1.0, 0.0, 0.0])
    result = DomesticEventEngine().run(
        frame,
        signals,
        BacktestConfig(
            market=MarketKey.A_SHARE,
            symbol="600519",
            commission_rate=0.0003,
            min_commission=5,
            slippage_bps=0,
            stamp_duty=0.0005,
        ),
    )

    assert result.status == "success"
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.size == 95_000
    assert trade.size % 100 == 0
    assert trade.pnl > 0
    # 卖出佣金 + 买入佣金 + 万五印花税
    assert trade.commission > 950_000 * 0.0005
    assert result.metrics.final_equity > 1_000_000


def test_a_share_minute_signal_cannot_sell_on_same_day() -> None:
    day = datetime(2026, 1, 5, 9, 30)
    next_day = datetime(2026, 1, 6, 9, 30)
    frame = frame_from_prices(
        [
            (day, 10.0, 10.0),
            (day + timedelta(minutes=1), 10.1, 10.2),
            (day + timedelta(minutes=2), 10.3, 10.4),
            (next_day, 10.5, 10.6),
        ]
    )
    signals = pd.Series([1.0, 0.0, 0.0, 0.0])
    result = DomesticEventEngine().run(
        frame,
        signals,
        BacktestConfig(
            market=MarketKey.A_SHARE,
            symbol="000001",
            period=Period.M1,
            slippage_bps=0,
        ),
    )

    assert len(result.trades) == 1
    assert result.trades[0].open_time.startswith("2026-01-05")
    assert result.trades[0].close_time.startswith("2026-01-06")


def test_futures_contract_multiplier_and_margin_produce_leveraged_pnl() -> None:
    start = datetime(2026, 1, 5, 9, 0)
    frame = frame_from_prices(
        [
            (start, 100.0, 100.0),
            (start + timedelta(days=1), 100.0, 101.0),
            (start + timedelta(days=2), 102.0, 102.0),
        ]
    )
    result = DomesticEventEngine().run(
        frame,
        pd.Series([1.0, 0.0, 0.0]),
        BacktestConfig(
            market=MarketKey.FUTURES,
            symbol="RB0",
            commission_rate=0,
            min_commission=0,
            slippage_bps=0,
            stamp_duty=0,
            allow_short=True,
        ),
    )

    assert len(result.trades) == 1
    trade = result.trades[0]
    # 95 万保证金 / (100 * 10 * 10%) = 9500 手
    assert trade.size == 9500
    assert trade.pnl == pytest.approx(190_000, abs=0.01)
    assert result.metrics.final_equity == pytest.approx(1_190_000, abs=0.01)
    assert trade.return_pct == pytest.approx(0.2, abs=1e-6)


def test_a_share_limit_up_blocks_market_buy() -> None:
    start = datetime(2026, 1, 5, 15, 0)
    frame = pd.DataFrame(
        [
            {
                "time": start.isoformat(timespec="minutes"),
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "volume": 1000,
            },
            {
                "time": (start + timedelta(days=1)).isoformat(timespec="minutes"),
                "open": 11.0,
                "high": 11.0,
                "low": 11.0,
                "close": 11.0,
                "volume": 1000,
            },
        ]
    )
    result = DomesticEventEngine().run(
        frame,
        pd.Series([1.0, 1.0]),
        BacktestConfig(market=MarketKey.A_SHARE, symbol="600519", slippage_bps=0),
    )
    assert result.trades == []
    assert result.metrics.final_equity == 1_000_000


def test_unknown_futures_requires_explicit_contract_metadata() -> None:
    with pytest.raises(InstrumentSpecError):
        resolve_instrument(MarketKey.FUTURES, "UNKNOWN0")
    spec = resolve_instrument(
        MarketKey.FUTURES,
        "UNKNOWN0",
        contract_multiplier=10,
        margin_rate=0.1,
        tick_size=0.5,
    )
    assert spec.contract_multiplier == 10


def test_explicit_zero_costs_are_not_replaced_by_defaults() -> None:
    spec = resolve_instrument(
        MarketKey.A_SHARE,
        "600519",
        commission_rate=0,
        min_commission=0,
        stamp_duty=0,
    )
    assert spec.commission_rate == 0
    assert spec.min_commission == 0
    assert spec.stamp_duty == 0


async def test_loader_rejects_simulated_response(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "backtest_require_real_data", True)

    async def fake_kline(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return KlineResponse(
            market=MarketKey.A_SHARE,
            symbol="600519",
            period=Period.D1,
            source="sim",
            bars=[
                KlineBar(
                    time="2026-01-05T15:00",
                    open=10,
                    high=10,
                    low=10,
                    close=10,
                )
            ],
        )

    monkeypatch.setattr(loader_module.market_service, "kline", fake_kline)
    with pytest.raises(MarketDataError, match="模拟行情"):
        await load_bars(MarketKey.A_SHARE, "600519", Period.D1)


async def test_local_adapter_can_reject_simulated_store(tmp_path) -> None:
    store = LocalDataStore(tmp_path)
    bars = frame_from_prices([(datetime.now(), 10.0, 10.0)])
    store.write(
        MarketKey.A_SHARE,
        "600519",
        Period.D1,
        [
            KlineBar(
                time=bars["time"].iloc[0],
                open=10,
                high=10,
                low=10,
                close=10,
                volume=100,
            )
        ],
        "sim",
        "none",
    )
    adapter = LocalStoreAdapter(
        MarketKey.A_SHARE,
        MARKET_INFO[MarketKey.A_SHARE],
        store,
        allow_simulated_source=False,
    )
    with pytest.raises(MarketDataError, match="模拟行情"):
        await adapter.kline("600519", Period.D1, adjust="none")
    with pytest.raises(MarketDataError, match="模拟行情"):
        await adapter.quote("600519")
