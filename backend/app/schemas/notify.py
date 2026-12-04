"""Signal notification API models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

NotificationChannel = Literal["email", "feishu", "wecom", "local"]


class SignalNotificationRequest(BaseModel):
    strategy_id: int = Field(gt=0)
    market: str = Field(min_length=1, max_length=32)
    symbol: str = Field(min_length=1, max_length=64)
    period: str = Field(default="1d", min_length=1, max_length=32)
    target_position: Literal[-1, 0, 1]
    price: float | None = Field(default=None, gt=0)
    signal_time: datetime
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("market", "symbol", "period")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("不能为空")
        return text


class NotificationChannelResult(BaseModel):
    channel: NotificationChannel
    enabled: bool
    sent: bool = False
    skipped: bool = False
    error: str | None = None


class SignalNotificationResponse(BaseModel):
    dispatched: bool
    deduplicated: bool = False
    reason: str = ""
    channels: list[NotificationChannelResult] = Field(default_factory=list)
