from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.schemas.market import MarketKey
from app.services.market.trading_calendar import (
    daily_data_state,
    latest_closed_session,
    market_is_open,
)


def test_china_exchange_holiday_uses_previous_real_session() -> None:
    shanghai = ZoneInfo("Asia/Shanghai")
    during_holiday = datetime(2026, 2, 18, 10, 0, tzinfo=shanghai)
    assert latest_closed_session(MarketKey.A_SHARE, during_holiday) == date(2026, 2, 13)
    assert daily_data_state(
        MarketKey.A_SHARE,
        "2026-02-13T15:00:00+08:00",
        during_holiday,
    ) == "current"
    assert daily_data_state(
        MarketKey.A_SHARE,
        "2026-02-12T15:00:00+08:00",
        during_holiday,
    ) == "stale"


def test_daily_session_respects_before_and_after_close() -> None:
    shanghai = ZoneInfo("Asia/Shanghai")
    before_close = datetime(2026, 2, 24, 10, 0, tzinfo=shanghai)
    after_close = datetime(2026, 2, 24, 16, 0, tzinfo=shanghai)
    assert latest_closed_session(MarketKey.A_SHARE, before_close) == date(2026, 2, 13)
    assert latest_closed_session(MarketKey.A_SHARE, after_close) == date(2026, 2, 24)
    assert market_is_open(MarketKey.A_SHARE, before_close) is True
    assert market_is_open(MarketKey.A_SHARE, after_close) is False


def test_us_weekend_and_forex_week_calendar() -> None:
    new_york = ZoneInfo("America/New_York")
    saturday = datetime(2026, 11, 21, 12, 0, tzinfo=new_york)
    assert latest_closed_session(MarketKey.US_STOCK, saturday) == date(2026, 11, 20)
    assert latest_closed_session(MarketKey.FOREX, saturday) == date(2026, 11, 20)
