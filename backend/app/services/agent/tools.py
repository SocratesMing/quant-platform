"""供 Deep Agent 调用的平台工具。

工具只做「读行情 / 校验 / 试跑」，不写数据库；
最终的策略落库与正式回测由编排层 ``service.py`` 统一执行，
保证问答产出与回测中心走同一条链路。
"""

from __future__ import annotations

import asyncio
import json
import math
from typing import Any

from langchain_core.tools import tool

from app.core.config import settings
from app.schemas.market import MarketKey, Period
from app.services.backtest.loader import load_bars
from app.services.backtest.runner import BacktestSpec, execute
from app.services.market.catalog import MARKET_INFO
from app.services.strategy.runtime import StrategyError, strategy_runtime

ADJUST_MARKETS = (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _as_market(value: str) -> MarketKey:
    try:
        return MarketKey(str(value).strip())
    except ValueError as exc:
        raise ValueError(
            f"未知市场 {value}，可选：{', '.join(item.value for item in MarketKey)}"
        ) from exc


def _as_period(value: str) -> Period:
    try:
        return Period(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"未知周期 {value}，可选：{', '.join(item.value for item in Period)}") from exc


@tool
async def list_markets() -> str:
    """列出平台支持的市场、默认品种、可用周期与是否支持五档盘口。"""
    items = [
        {
            "market": key.value,
            "name": info.name,
            "default_symbols": list(info.default_symbols),
            "periods": [period.value for period in info.periods],
            "currency": info.currency,
        }
        for key, info in MARKET_INFO.items()
    ]
    return _dumps({"markets": items})


@tool
async def get_market_overview(
    market: str, symbol: str, period: str = "1d", bars: int = 250
) -> str:
    """获取某个标的的近期行情概览，用于选择策略参数。

    Args:
        market: 市场 key，例如 a_share / futures / metals / forex / us_stock / hk_stock。
        symbol: 标的代码，例如 600519 / RB0 / EURUSD / AAPL。
        period: K 线周期，例如 1d / 60m / 5m。
        bars: 取多少根 K 线，建议 120~500。
    """
    market_key = _as_market(market)
    period_key = _as_period(period)
    limit = max(30, min(int(bars), 1000))
    frame, response = await load_bars(
        market_key,
        symbol,
        period_key,
        limit=limit,
        adjust="qfq" if market_key in ADJUST_MARKETS else "none",
    )
    if frame.empty:
        return _dumps({"ok": False, "message": "行情数据为空"})

    close = frame["close"].astype(float)
    returns = close.pct_change().dropna()
    periods_per_year = 252 if period_key in (Period.D1, Period.W1, Period.MON1) else 252 * 4
    volatility = float(returns.std() * math.sqrt(periods_per_year)) if len(returns) > 1 else 0.0
    ma_short = float(close.tail(5).mean())
    ma_long = float(close.tail(20).mean()) if len(close) >= 20 else float(close.mean())
    return _dumps(
        {
            "ok": True,
            "market": market_key.value,
            "symbol": response.symbol,
            "name": response.name,
            "period": period_key.value,
            "source": response.source,
            "bars": len(frame),
            "start": str(frame["time"].iloc[0]),
            "end": str(frame["time"].iloc[-1]),
            "last_close": float(close.iloc[-1]),
            "period_return": float(close.iloc[-1] / close.iloc[0] - 1) if close.iloc[0] else 0.0,
            "annualized_volatility": round(volatility, 4),
            "trend": "up" if ma_short > ma_long else "down",
            "ma5": round(ma_short, 6),
            "ma20": round(ma_long, 6),
            "min_close": float(close.min()),
            "max_close": float(close.max()),
        }
    )


@tool
async def validate_strategy_code(code: str) -> str:
    """校验策略代码是否满足平台契约，返回参数声明与错误清单。

    只要返回 ok=false，就必须修改代码后重新调用本工具。
    """
    try:
        namespace = await asyncio.to_thread(strategy_runtime.load, code, use_cache=False)
    except StrategyError as exc:
        return _dumps({"ok": False, "message": str(exc), "errors": exc.errors})
    except Exception as exc:  # noqa: BLE001
        return _dumps({"ok": False, "message": f"{type(exc).__name__}: {exc}", "errors": [str(exc)]})
    return _dumps(
        {
            "ok": True,
            "message": "代码校验通过",
            "param_specs": [spec.model_dump() for spec in namespace.param_specs],
        }
    )


@tool
async def preview_backtest(
    code: str,
    market: str,
    symbol: str,
    period: str = "1d",
    bars: int = 500,
    params: dict[str, Any] | None = None,
) -> str:
    """用平台真实回测引擎快速试跑一段策略代码（不落库），返回核心指标。

    建议在最终定稿前调用一次，确认策略能产生成交且风险指标合理。
    """
    market_key = _as_market(market)
    period_key = _as_period(period)
    spec = BacktestSpec(
        code=code,
        market=market_key,
        symbol=symbol,
        period=period_key,
        params=dict(params or {}),
        bars=max(50, min(int(bars), 2000)),
        adjust="qfq" if market_key in ADJUST_MARKETS else "none",
        name=f"{market_key.value}/{symbol}",
        engine="domestic",
        persist=False,
    )
    try:
        result = await execute(None, spec)
    except Exception as exc:  # noqa: BLE001
        return _dumps({"ok": False, "message": f"回测失败：{type(exc).__name__}: {exc}"})

    metrics = result.metrics
    return _dumps(
        {
            "ok": result.status == "success",
            "status": result.status,
            "engine": result.engine,
            "bars": len(result.equity_curve),
            "total_return": round(metrics.total_return, 4),
            "annual_return": round(metrics.annual_return, 4),
            "benchmark_return": round(metrics.benchmark_return, 4),
            "sharpe_ratio": round(metrics.sharpe_ratio, 3),
            "max_drawdown": round(metrics.max_drawdown, 4),
            "win_rate": round(metrics.win_rate, 4),
            "trade_count": metrics.trade_count,
            "final_equity": round(metrics.final_equity, 2),
            "error": result.error,
            "logs": result.logs[-3:],
        }
    )


QUANT_TOOLS = [list_markets, get_market_overview, validate_strategy_code, preview_backtest]


def market_context_defaults() -> dict[str, Any]:
    """给编排层兜底用的默认市场 / 标的。"""
    key = next(iter(MARKET_INFO))
    info = MARKET_INFO[key]
    return {
        "market": key.value,
        "symbol": info.default_symbols[0] if info.default_symbols else "",
        "period": info.periods[0].value if info.periods else Period.D1.value,
        "bars": settings.agent_default_bars,
    }


__all__ = [
    "QUANT_TOOLS",
    "get_market_overview",
    "list_markets",
    "market_context_defaults",
    "preview_backtest",
    "validate_strategy_code",
]
