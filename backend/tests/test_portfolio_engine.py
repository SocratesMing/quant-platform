from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from app.schemas.market import MarketKey, Period
from app.services.backtest.engine import BacktestConfig
from app.services.backtest.portfolio_engine import PortfolioEventEngine


def _frame(rows: list[tuple[datetime, float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "time": stamp.isoformat(timespec="minutes"),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1_000_000,
                "amount": close * 1_000_000,
            }
            for stamp, open_price, high, low, close in rows
        ]
    )


def test_portfolio_take_profit_keeps_symbol_and_sector() -> None:
    start = datetime(2026, 1, 5, 9, 30)
    stock = _frame(
        [
            (start, 10.0, 10.2, 9.8, 10.0),
            (start + timedelta(days=1), 10.1, 10.4, 10.0, 10.2),
            (start + timedelta(days=2), 10.4, 12.0, 10.3, 11.5),
        ]
    )
    market = stock.copy()
    weights = pd.DataFrame(
        [[1.0], [1.0], [1.0]],
        index=pd.to_datetime([row[0] for row in [
            (start, 0, 0, 0, 0),
            (start + timedelta(days=1), 0, 0, 0, 0),
            (start + timedelta(days=2), 0, 0, 0, 0),
        ]]),
        columns=["600519"],
    )
    config = BacktestConfig(
        market=MarketKey.A_SHARE,
        symbol="测试组合",
        period=Period.D1,
        commission_rate=0,
        min_commission=0,
        slippage_bps=0,
        stamp_duty=0,
        params={
            "take_profit_pct": 0.10,
            "stop_loss_pct": 0.05,
            "trailing_stop_pct": 0.20,
            "max_holding_days": 10,
        },
    )
    result = PortfolioEventEngine().run(
        {"600519": stock},
        market,
        weights,
        {"600519": {"name": "贵州茅台", "sector": "白酒"}},
        config,
    )

    assert result.status == "success"
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.symbol == "600519"
    assert trade.name == "贵州茅台"
    assert trade.sector == "白酒"
    assert trade.exit_reason == "take_profit"


def test_portfolio_can_stay_in_cash() -> None:
    start = datetime(2026, 1, 5, 9, 30)
    stock = _frame([(start + timedelta(days=i), 10, 10.1, 9.9, 10) for i in range(3)])
    market = stock.copy()
    weights = pd.DataFrame(
        0.0,
        index=pd.to_datetime([row[0] for row in [
            (start, 0, 0, 0, 0),
            (start + timedelta(days=1), 0, 0, 0, 0),
            (start + timedelta(days=2), 0, 0, 0, 0),
        ]]),
        columns=["600519"],
    )
    result = PortfolioEventEngine().run(
        {"600519": stock},
        market,
        weights,
        {"600519": {"name": "贵州茅台", "sector": "白酒"}},
        BacktestConfig(market=MarketKey.A_SHARE, symbol="现金测试", period=Period.D1),
    )
    assert result.trades == []
    assert result.metrics.final_equity == 1_000_000
