"""行情中心相关数据结构。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MarketKey(StrEnum):
    """六大市场枚举。前后端共用同一套 key。"""

    A_SHARE = "a_share"
    FUTURES = "futures"
    METALS = "metals"
    FOREX = "forex"
    US_STOCK = "us_stock"
    HK_STOCK = "hk_stock"


class Period(StrEnum):
    """K 线周期。"""

    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "60m"
    D1 = "1d"
    W1 = "1w"
    MON1 = "1M"


class MarketInfo(BaseModel):
    key: MarketKey
    name: str
    currency: str
    timezone: str
    periods: list[Period]
    default_symbols: list[str] = Field(default_factory=list)
    source: str
    description: str = ""
    supports_orderbook: bool = True
    trading_hours: str = ""


class SymbolInfo(BaseModel):
    symbol: str
    name: str
    market: MarketKey
    exchange: str = ""
    currency: str = ""
    industry: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class KlineBar(BaseModel):
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: float = 0.0
    open_interest: float = 0.0


class KlineResponse(BaseModel):
    market: MarketKey
    symbol: str
    name: str = ""
    period: Period
    adjust: str = "none"
    source: str = "unknown"
    revision: int = 0
    data_as_of: str = ""
    fetched_at: str = ""
    freshness: str = ""
    bars: list[KlineBar] = Field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.bars)




class OrderBookLevel(BaseModel):
    level: int
    price: float
    volume: float


class OrderBookResponse(BaseModel):
    market: MarketKey
    symbol: str
    bids: list[OrderBookLevel] = Field(default_factory=list)
    asks: list[OrderBookLevel] = Field(default_factory=list)
    bids_volume: float = 0.0
    asks_volume: float = 0.0
    spread: float = 0.0
    timestamp: str = ""
    data_as_of: str = ""
    fetched_at: str = ""
    freshness: str = ""
    source: str = "unknown"


class QuoteSnapshot(BaseModel):
    market: MarketKey
    symbol: str
    name: str = ""
    price: float = 0.0
    prev_close: float = 0.0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    change: float = 0.0
    change_pct: float = 0.0
    volume: float = 0.0
    amount: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    amplitude: float = 0.0
    turnover_rate: float = 0.0
    currency: str = ""
    status: str = "trading"
    timestamp: str = ""
    data_as_of: str = ""
    fetched_at: str = ""
    freshness: str = ""
    source: str = "unknown"
    extra: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def empty(cls, market: MarketKey, symbol: str) -> QuoteSnapshot:
        return cls(market=market, symbol=symbol, timestamp=datetime.now().isoformat(timespec="seconds"))
