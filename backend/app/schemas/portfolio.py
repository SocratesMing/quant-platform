"""Request/response models for the manual holdings API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class HoldingIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    name: str = Field(default="", max_length=64)
    side: Literal[-1, 0, 1] = Field(default=0, description="1 多头 / -1 空头 / 0 空仓")
    quantity: float = Field(default=0.0, ge=0, description="股数；A 股 1 手 = 100 股")
    cost_price: float | None = Field(default=None, gt=0)
    reference_price: float | None = Field(default=None, gt=0)
    note: str = Field(default="", max_length=200)
    updated_at: str = Field(default="", max_length=32)

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        text = value.strip().upper()
        if not text:
            raise ValueError("标的不为空")
        return text


class HoldingsPayload(BaseModel):
    holdings: list[HoldingIn] = Field(default_factory=list)


class HoldingsResponse(BaseModel):
    holdings: list[HoldingIn]
    file: str
