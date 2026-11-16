"""自定义因子定义、预览和回测入参。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.market import MarketKey, Period

FactorMethod = Literal["threshold", "zscore", "percentile"]
FactorEngine = Literal["domestic", "fast", "nautilus"]


class FactorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    expression: str = Field(min_length=1, max_length=4000)
    method: FactorMethod = "zscore"
    market: MarketKey = MarketKey.A_SHARE
    symbol: str = Field(default="000001", min_length=1, max_length=64)
    period: Period = Period.D1
    adjust: Literal["none", "qfq", "hfq"] = "qfq"
    window: int = Field(default=60, ge=5, le=500)
    long_threshold: float = 1.0
    short_threshold: float = -1.0
    allow_short: bool = False
    bars: int = Field(default=500, ge=50, le=5000)
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("name", "expression")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("不能为空")
        return text

    @model_validator(mode="after")
    def _validate_rule(self) -> FactorCreate:
        if self.long_threshold <= self.short_threshold:
            raise ValueError("多头阈值必须大于空头阈值")
        if self.method == "percentile" and not (
            0 <= self.short_threshold < self.long_threshold <= 1
        ):
            raise ValueError("分位数阈值必须位于 [0, 1]，例如 0.2 / 0.8")
        return self


class FactorUpdate(FactorCreate):
    pass


class FactorRead(FactorCreate):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FactorPreviewRequest(BaseModel):
    market: MarketKey | None = None
    symbol: str | None = Field(default=None, min_length=1, max_length=64)
    period: Period | None = None
    adjust: Literal["none", "qfq", "hfq"] | None = None
    bars: int | None = Field(default=None, ge=50, le=5000)
    start: str | None = None
    end: str | None = None


class FactorPreviewPoint(BaseModel):
    time: str
    close: float
    raw: float | None = None
    value: float | None = None
    signal: int = 0


class FactorStats(BaseModel):
    valid_points: int = 0
    coverage: float = 0.0
    mean: float = 0.0
    std: float = 0.0
    min: float = 0.0
    max: float = 0.0
    last: float | None = None
    long_bars: int = 0
    short_bars: int = 0
    flat_bars: int = 0
    switch_count: int = 0


class FactorPreview(BaseModel):
    factor_id: int
    name: str
    expression: str
    method: FactorMethod
    market: MarketKey
    symbol: str
    symbol_name: str = ""
    period: Period
    adjust: str
    window: int
    long_threshold: float
    short_threshold: float
    allow_short: bool
    source: str
    bars: int
    start: str = ""
    end: str = ""
    stats: FactorStats = Field(default_factory=FactorStats)
    points: list[FactorPreviewPoint] = Field(default_factory=list)


class FactorBacktestRequest(BaseModel):
    name: str = ""
    market: MarketKey | None = None
    symbol: str | None = Field(default=None, min_length=1, max_length=64)
    period: Period | None = None
    start: str | None = None
    end: str | None = None
    bars: int | None = Field(default=None, ge=50, le=5000)
    initial_capital: float = Field(default=1_000_000.0, gt=0)
    commission_rate: float | None = Field(default=None, ge=0, le=0.05)
    min_commission: float | None = Field(default=None, ge=0)
    slippage_bps: float = Field(default=1.0, ge=0, le=200)
    stamp_duty: float = Field(default=0.0005, ge=0, le=0.05)
    position_pct: float = Field(default=0.95, gt=0, le=1)
    allow_short: bool | None = None
    contract_multiplier: float | None = Field(default=None, gt=0)
    margin_rate: float | None = Field(default=None, gt=0, le=1)
    lot_size: int | None = Field(default=None, ge=1)
    tick_size: float | None = Field(default=None, gt=0)
    t_plus_one: bool | None = None
    price_limit_pct: float | None = Field(default=None, ge=0, le=0.5)
    commission_per_lot: float = Field(default=0.0, ge=0)
    close_today_commission_rate: float = Field(default=0.0, ge=0, le=0.05)
    enforce_price_limit: bool = True
    engine: FactorEngine = "domestic"
