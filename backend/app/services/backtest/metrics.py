"""回测绩效指标（纯函数，便于单元测试）。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from app.schemas.backtest import BacktestMetrics


def max_drawdown(equity: pd.Series) -> tuple[float, int, pd.Series]:
    """返回 (最大回撤, 最长回撤持续K线数, 回撤序列)。"""
    if equity.empty:
        return 0.0, 0, pd.Series(dtype="float64")
    running_max = equity.cummax()
    drawdown = equity / running_max - 1.0
    worst = float(drawdown.min()) if not drawdown.empty else 0.0

    longest = 0
    current = 0
    for value in drawdown:
        if value < -1e-12:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return worst, longest, drawdown


def _safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    if denominator in (0, 0.0) or math.isnan(denominator):
        return default
    return numerator / denominator


def compute_metrics(
    equity: pd.Series,
    returns: pd.Series,
    trades: Sequence[dict[str, Any]],
    *,
    initial_capital: float,
    periods_per_year: int = 252,
    risk_free_rate: float = 0.02,
    total_commission: float = 0.0,
    turnover: float = 0.0,
) -> BacktestMetrics:
    """根据净值曲线与成交记录计算关键指标。"""
    if equity.empty:
        return BacktestMetrics(initial_capital=initial_capital, final_equity=initial_capital)

    final_equity = float(equity.iloc[-1])
    total_return = _safe_div(final_equity, initial_capital) - 1.0
    bars = max(1, len(equity))
    years = bars / periods_per_year
    annual_return = (1 + total_return) ** (1 / years) - 1 if years > 0 and total_return > -1 else total_return

    clean_returns = returns.replace([np.inf, -np.inf], np.nan).dropna()
    annual_volatility = float(clean_returns.std(ddof=1) * math.sqrt(periods_per_year)) if len(clean_returns) > 1 else 0.0
    rf_per_period = risk_free_rate / periods_per_year
    excess = clean_returns - rf_per_period
    sharpe = (
        float(excess.mean() / clean_returns.std(ddof=1) * math.sqrt(periods_per_year))
        if len(clean_returns) > 1 and clean_returns.std(ddof=1) > 0
        else 0.0
    )
    downside = clean_returns[clean_returns < 0]
    downside_std = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = (
        float(excess.mean() / downside_std * math.sqrt(periods_per_year)) if downside_std > 0 else 0.0
    )

    worst, longest, _ = max_drawdown(equity)
    calmar = _safe_div(annual_return, abs(worst))

    wins = [float(item["pnl"]) for item in trades if float(item["pnl"]) > 0]
    losses = [float(item["pnl"]) for item in trades if float(item["pnl"]) < 0]
    trade_count = len(trades)
    win_rate = _safe_div(len(wins), trade_count)
    profit_factor = _safe_div(sum(wins), abs(sum(losses)), float("inf") if wins else 0.0)
    if profit_factor == float("inf"):
        profit_factor = 0.0 if not wins else 99.0
    holding = [float(item.get("holding_bars", 0)) for item in trades]

    return BacktestMetrics(
        initial_capital=round(initial_capital, 2),
        final_equity=round(final_equity, 2),
        total_return=round(total_return, 6),
        annual_return=round(annual_return, 6),
        benchmark_return=round(float(returns.attrs.get("benchmark_return", 0.0)), 6),
        excess_return=round(total_return - float(returns.attrs.get("benchmark_return", 0.0)), 6),
        annual_volatility=round(annual_volatility, 6),
        sharpe_ratio=round(sharpe, 4),
        sortino_ratio=round(sortino, 4),
        calmar_ratio=round(calmar, 4),
        max_drawdown=round(worst, 6),
        max_drawdown_duration=longest,
        win_rate=round(win_rate, 4),
        profit_factor=round(profit_factor, 4),
        trade_count=trade_count,
        avg_win=round(float(np.mean(wins)), 2) if wins else 0.0,
        avg_loss=round(float(np.mean(losses)), 2) if losses else 0.0,
        avg_holding_bars=round(float(np.mean(holding)), 2) if holding else 0.0,
        turnover=round(turnover, 4),
        total_commission=round(total_commission, 2),
    )
