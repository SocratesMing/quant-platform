from __future__ import annotations

import pytest

from app.schemas.market import MarketKey, QuoteSnapshot
from app.services.market import service as service_module
from app.services.market.market_time import normalize_market_time, utc_now_iso
from app.services.market.service import MarketService


def test_market_time_adds_exchange_offset_to_naive_bar_time() -> None:
    assert normalize_market_time(MarketKey.A_SHARE, "2026-11-10T15:00") == (
        "2026-11-10T15:00:00+08:00"
    )
    assert normalize_market_time(MarketKey.US_STOCK, "2026-11-10T16:00") == (
        "2026-11-10T16:00:00-05:00"
    )


def test_market_time_converts_aware_utc_to_exchange_timezone() -> None:
    assert normalize_market_time(
        MarketKey.US_STOCK,
        "2026-11-10T21:00:00+00:00",
    ) == "2026-11-10T16:00:00-05:00"
    assert utc_now_iso().endswith("+00:00")


async def test_quote_without_real_market_time_keeps_data_as_of_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAdapter:
        async def quote(self, symbol: str) -> QuoteSnapshot:
            return QuoteSnapshot(
                market=MarketKey.US_STOCK,
                symbol=symbol,
                price=100,
                timestamp="2026-11-10T16:30:00",
                source="fake",
            )

    monkeypatch.setattr(service_module, "get_adapter", lambda _market: FakeAdapter())
    quote = await MarketService().quote(MarketKey.US_STOCK, "NO_REAL_TIME")
    assert quote.data_as_of == ""
    assert quote.fetched_at.endswith("+00:00")
