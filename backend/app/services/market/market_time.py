"""行情时间归一化：交易所本地时间 + UTC 抓取时间。"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.schemas.market import MarketKey
from app.services.market.catalog import MARKET_INFO


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def market_timezone(market: MarketKey) -> ZoneInfo:
    name = MARKET_INFO[market].timezone
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def normalize_market_time(market: MarketKey, value: str | None) -> str:
    """把上游时间解释为交易所本地时间，并输出带偏移的 ISO 串。"""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=market_timezone(market))
    else:
        parsed = parsed.astimezone(market_timezone(market))
    return parsed.isoformat(timespec="seconds")
