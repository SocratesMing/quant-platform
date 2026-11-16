"""自选模块出入参。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.market import MarketKey


class WatchItemCreate(BaseModel):
    market: MarketKey
    symbol: str = Field(min_length=1, max_length=64)
    name: str = ""
    note: str = ""


class WatchItemRead(BaseModel):
    id: int
    market: MarketKey
    symbol: str
    name: str = ""
    note: str = ""
    sort_order: int = 0
    created_at: datetime

    model_config = {"from_attributes": True}


class WatchGroup(BaseModel):
    market: MarketKey
    label: str
    items: list[WatchItemRead] = Field(default_factory=list)


class WatchQuote(BaseModel):
    market: MarketKey
    symbol: str
    name: str = ""
    price: float = 0.0
    prev_close: float = 0.0
    change: float = 0.0
    change_pct: float = 0.0
    volume: float = 0.0
    amount: float = 0.0
    currency: str = ""
    timestamp: str = ""
    source: str = ""
    status: str = "ok"
