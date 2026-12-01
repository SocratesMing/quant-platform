"""交易日历与每日行情新鲜度。"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import cache

import exchange_calendars as xcals
import pandas as pd

from app.schemas.market import MarketKey
from app.services.market.market_time import market_timezone

CALENDAR_NAMES: dict[MarketKey, str] = {
    MarketKey.A_SHARE: "XSHG",
    MarketKey.FUTURES: "XSHG",
    MarketKey.METALS: "XSHG",
    MarketKey.FOREX: "24/5",
    MarketKey.US_STOCK: "XNYS",
    MarketKey.HK_STOCK: "XHKG",
}

FALLBACK_CLOSE: dict[MarketKey, time] = {
    MarketKey.A_SHARE: time(15, 0),
    MarketKey.FUTURES: time(15, 0),
    MarketKey.METALS: time(15, 30),
    MarketKey.FOREX: time(23, 59),
    MarketKey.US_STOCK: time(16, 0),
    MarketKey.HK_STOCK: time(16, 0),
}


@cache
def _calendar(name: str):  # noqa: ANN202
    return xcals.get_calendar(name)


def _weekday_session(market: MarketKey, local_now: datetime) -> date:
    candidate = local_now.date()
    if local_now.weekday() >= 5 or local_now.time() < FALLBACK_CLOSE[market]:
        candidate -= timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def is_trading_day(
    market: MarketKey,
    now: datetime | None = None,
    *,
    day: date | None = None,
) -> bool:
    """指定日期是否为交易所交易日（用于每日信号推送的休市跳过）。"""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    target = day or moment.astimezone(market_timezone(market)).date()
    try:
        calendar = _calendar(CALENDAR_NAMES[market])
        return bool(calendar.is_session(pd.Timestamp(target)))
    except Exception:  # noqa: BLE001 - 日历范围或依赖异常时退回工作日
        return target.weekday() < 5


def latest_closed_session(
    market: MarketKey,
    now: datetime | None = None,
) -> date | None:
    """返回当前时刻最近一个已经收盘的交易日。"""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    local_now = moment.astimezone(market_timezone(market))
    try:
        calendar = _calendar(CALENDAR_NAMES[market])
        session = calendar.date_to_session(
            pd.Timestamp(local_now.date()),
            direction="previous",
        )
        close = calendar.session_close(session).tz_convert("UTC").to_pydatetime()
        if close > moment:
            session = calendar.previous_session(session)
        return session.date()
    except Exception:  # noqa: BLE001 - 日历范围或依赖异常时退回工作日
        return _weekday_session(market, local_now)


def market_is_open(market: MarketKey, now: datetime | None = None) -> bool:
    """交易所日历判断当前是否处于连续交易时段。"""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        calendar = _calendar(CALENDAR_NAMES[market])
        local_date = moment.astimezone(market_timezone(market)).date()
        session = calendar.date_to_session(
            pd.Timestamp(local_date),
            direction="previous",
        )
        if session.date() != local_date:
            return False
        opens = calendar.session_open(session).tz_convert("UTC").to_pydatetime()
        closes = calendar.session_close(session).tz_convert("UTC").to_pydatetime()
        return opens <= moment < closes
    except Exception:  # noqa: BLE001
        local_now = moment.astimezone(market_timezone(market))
        return (
            local_now.weekday() < 5
            and time(0, 0) <= local_now.time() < FALLBACK_CLOSE[market]
        )


def daily_data_state(
    market: MarketKey,
    data_as_of: str | None,
    now: datetime | None = None,
) -> str:
    """返回 current / stale / unknown，专门用于日线及日线回退快照。"""
    text = str(data_as_of or "").strip()
    if not text:
        return "unknown"
    try:
        data_time = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    zone = market_timezone(market)
    if data_time.tzinfo is None:
        data_time = data_time.replace(tzinfo=zone)
    expected = latest_closed_session(market, now)
    if expected is None:
        return "unknown"
    data_date = data_time.astimezone(zone).date()
    return "current" if data_date >= expected else "stale"
