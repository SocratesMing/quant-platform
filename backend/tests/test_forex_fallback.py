from __future__ import annotations

import pytest

from app.services.market import akshare_source
from app.services.market.base import MarketDataError


async def test_frankfurter_daily_reference_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return

        def json(self) -> dict:
            return {
                "base": "EUR",
                "rates": {
                    "2026-10-22": {"USD": 1.1150},
                    "2026-10-23": {"USD": 1.1193},
                },
            }

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def __aenter__(self):  # noqa: ANN204
            return self

        async def __aexit__(self, *args) -> None:  # noqa: ANN002
            return

        async def get(self, url: str, params: dict) -> FakeResponse:
            assert url.endswith("/2026-10-01..2026-10-26")
            assert params == {"from": "EUR", "to": "USD"}
            return FakeResponse()

    monkeypatch.setattr(akshare_source.httpx, "AsyncClient", FakeClient)
    frame = await akshare_source.AkshareAdapter._frankfurter_frame("EURUSD", "20261001", "20261026")
    assert list(frame.columns) == ["date", "open", "high", "low", "close", "volume", "amount"]
    assert frame.iloc[-1]["close"] == 1.1193
    assert frame.iloc[-1]["high"] == frame.iloc[-1]["close"]
    assert frame.iloc[-1]["volume"] == 0


async def test_frankfurter_rejects_invalid_pair() -> None:
    with pytest.raises(MarketDataError):
        await akshare_source.AkshareAdapter._frankfurter_frame("INVALID", "20260101", "20260102")
