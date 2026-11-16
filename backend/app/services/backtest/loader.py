"""把行情中心的 K 线转换为回测用的 DataFrame。"""

from __future__ import annotations

import asyncio

import pandas as pd

from app.core.config import settings
from app.schemas.market import KlineResponse, MarketKey, Period
from app.services.market.base import MarketDataError
from app.services.market.local_source import is_simulated_source
from app.services.market.service import market_service

FRAME_COLUMNS = ["time", "open", "high", "low", "close", "volume", "amount", "open_interest"]


def bars_to_frame(response: KlineResponse) -> pd.DataFrame:
    frame = pd.DataFrame(
        [
            {
                "time": bar.time,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
                "amount": bar.amount,
                "open_interest": bar.open_interest,
            }
            for bar in response.bars
        ]
    )
    if frame.empty:
        return pd.DataFrame(columns=FRAME_COLUMNS)
    frame = frame.dropna(subset=["close"]).reset_index(drop=True)
    frame["time"] = frame["time"].astype(str)
    return frame


async def load_bars(
    market: MarketKey | str,
    symbol: str,
    period: Period | str = Period.D1,
    *,
    limit: int = 500,
    start: str | None = None,
    end: str | None = None,
    adjust: str = "qfq",
) -> tuple[pd.DataFrame, KlineResponse]:
    """返回 (DataFrame, 原始响应)。响应中保留了数据源信息，便于结果溯源。"""
    response = await market_service.kline(
        market=market,
        symbol=symbol,
        period=Period(period),
        limit=limit,
        start=start,
        end=end,
        adjust=adjust,
        allow_simulated=not settings.backtest_require_real_data,
    )
    if settings.backtest_require_real_data and is_simulated_source(response.source):
        raise MarketDataError(f"回测拒绝模拟行情：{response.source}")
    return bars_to_frame(response), response


async def load_portfolio_frames(
    symbols: list[str],
    *,
    start: str | None,
    end: str | None,
    limit: int = 800,
    market_symbol: str = "000300",
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, dict[str, str]]:
    """并发读取多标的真实日线，返回候选池、市场基准和来源映射。"""
    codes = list(dict.fromkeys(symbol for symbol in symbols if symbol))
    if not codes:
        raise MarketDataError("组合回测候选池为空")
    semaphore = asyncio.Semaphore(8)
    sources: dict[str, str] = {}

    async def one(symbol: str) -> tuple[str, pd.DataFrame | None]:
        async with semaphore:
            try:
                frame, response = await load_bars(
                    MarketKey.A_SHARE,
                    symbol,
                    Period.D1,
                    limit=limit,
                    start=start,
                    end=end,
                    adjust="qfq",
                )
                sources[symbol] = response.source
                return symbol, frame
            except Exception:
                return symbol, None

    outcomes = await asyncio.gather(*(one(symbol) for symbol in codes))
    frames = {symbol: frame for symbol, frame in outcomes if frame is not None and not frame.empty}
    if not frames:
        raise MarketDataError("组合候选池没有可用真实行情")
    market_frame, market_response = await load_bars(
        MarketKey.A_SHARE,
        market_symbol,
        Period.D1,
        limit=limit,
        start=start,
        end=end,
        adjust="qfq",
    )
    sources[market_symbol] = market_response.source
    return frames, market_frame, sources
