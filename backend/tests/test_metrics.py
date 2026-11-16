from __future__ import annotations

import numpy as np
import pandas as pd

from app.services.backtest.metrics import compute_metrics, max_drawdown


def test_max_drawdown_detects_worst_drop() -> None:
    equity = pd.Series([100.0, 120.0, 90.0, 95.0, 130.0])
    worst, duration, series = max_drawdown(equity)
    assert worst == -0.25
    assert duration == 2
    assert len(series) == len(equity)


def test_metrics_on_rising_curve() -> None:
    equity = pd.Series(np.linspace(1.0, 1.5, 252))
    returns = equity.pct_change().fillna(0.0)
    metrics = compute_metrics(equity, returns, [], initial_capital=1.0)
    assert metrics.total_return > 0.49
    assert metrics.max_drawdown == 0.0
    assert metrics.trade_count == 0
    assert metrics.annual_return >= 0.499


def test_metrics_trade_statistics() -> None:
    equity = pd.Series([1.0, 1.1, 1.05, 1.2])
    returns = equity.pct_change().fillna(0.0)
    trades = [
        {"pnl": 100.0, "holding_bars": 3},
        {"pnl": -40.0, "holding_bars": 5},
        {"pnl": 60.0, "holding_bars": 2},
    ]
    metrics = compute_metrics(equity, returns, trades, initial_capital=1.0, total_commission=12.0)
    assert metrics.trade_count == 3
    assert metrics.win_rate == round(2 / 3, 4)
    assert metrics.profit_factor == 4.0
    assert metrics.total_commission == 12.0
    assert metrics.avg_holding_bars == round(10 / 3, 2)


def test_metrics_handles_empty_curve() -> None:
    metrics = compute_metrics(pd.Series(dtype="float64"), pd.Series(dtype="float64"), [], initial_capital=100.0)
    assert metrics.initial_capital == 100.0
    assert metrics.trade_count == 0
