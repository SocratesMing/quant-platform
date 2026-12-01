"""把行情中心的 K 线转换为回测用的 DataFrame。"""

from __future__ import annotations

import asyncio

import pandas as pd

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import KlineResponse, MarketKey, Period
from app.services.market.base import MarketDataError
from app.services.market.local_source import is_simulated_source
from app.services.market.service import market_service
from app.services.market.store import get_store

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
        allow_local=True,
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
    try:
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
    except Exception as exc:  # noqa: BLE001 - 基准过期不应拖垮整个组合
        proxy = _equal_weight_frame(frames)
        fallback = None if proxy is not None else _stale_local_frame(market_symbol, limit)
        if proxy is not None and not proxy.empty:
            logger.warning("基准 {} 取数失败，改用候选池等权指数：{}", market_symbol, exc)
            market_frame = proxy
            sources[market_symbol] = "proxy:equal_weight"
        elif fallback is not None and not fallback.empty:
            logger.warning("基准 {} 取数失败，退回本地最新序列：{}", market_symbol, exc)
            market_frame = fallback
            sources[market_symbol] = "local:stale"
        else:
            raise
    return frames, market_frame, sources


def _stale_local_frame(symbol: str, limit: int) -> pd.DataFrame | None:
    """基准指数在新交易日数据未就绪时，允许使用本地最后一条序列。"""
    try:
        bars = get_store().read(
            MarketKey.A_SHARE,
            symbol,
            Period.D1,
            "qfq",
            limit=limit,
        )
    except Exception:  # noqa: BLE001 - 本地库不可用则保持原异常
        return None
    if not bars:
        return None
    response = KlineResponse(
        market=MarketKey.A_SHARE,
        symbol=symbol,
        period=Period.D1,
        adjust="qfq",
        source="local:stale",
        bars=bars,
    )
    return bars_to_frame(response)


def _equal_weight_frame(frames: dict[str, pd.DataFrame]) -> pd.DataFrame | None:
    """用候选池等权归一化收盘价构造市场基准，保证 MA 状态每天可更新。"""
    if not frames:
        return None
    close_parts: dict[str, pd.Series] = {}
    volume_parts: dict[str, pd.Series] = {}
    for symbol, frame in frames.items():
        if frame is None or frame.empty or "time" not in frame:
            continue
        data = frame.set_index("time")
        close_parts[symbol] = pd.to_numeric(data["close"], errors="coerce")
        volume_parts[symbol] = pd.to_numeric(data.get("volume", 0.0), errors="coerce")
    if not close_parts:
        return None
    close = pd.DataFrame(close_parts).sort_index().ffill()
    base = close.apply(lambda column: column.dropna().iloc[0] if column.notna().any() else None)
    normalized = close.div(base.replace(0, pd.NA))
    proxy_close = normalized.mean(axis=1).ffill()
    volume = pd.DataFrame(volume_parts).sort_index().mean(axis=1).reindex(close.index).fillna(0.0)
    return pd.DataFrame(
        {
            "time": close.index,
            "open": proxy_close.to_numpy(),
            "high": proxy_close.to_numpy(),
            "low": proxy_close.to_numpy(),
            "close": proxy_close.to_numpy(),
            "volume": volume.to_numpy(),
            "amount": (volume * 0.0).to_numpy(),
        }
    )
