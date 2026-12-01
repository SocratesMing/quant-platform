"""Fuyao 官方 SDK 适配器的字段归一化与代码映射。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.config import settings
from app.schemas.market import MarketKey, Period
from app.services.market.catalog import MARKET_INFO
from app.services.market.providers import fuyao_source


def _ms(day: str) -> int:
    stamp = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    return int(stamp.timestamp() * 1000)


class FakeSdkProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def historical(self, **kwargs):
        self.calls.append(kwargs)
        return [
            {
                "date_ms": _ms("2026-11-12"),
                "open_price": 10.0,
                "high_price": 10.8,
                "low_price": 9.9,
                "close_price": 10.6,
                "volume": 1200,
                "turnover": 12600,
            },
            {
                "date_ms": _ms("2026-11-13"),
                "open_price": 10.7,
                "high_price": 11.0,
                "low_price": 10.5,
                "close_price": 10.9,
                "volume": 1500,
                "turnover": 16200,
            },
        ]


def test_thscode_inference_and_validation() -> None:
    from marketdb.providers import RestProvider  # noqa: PLC0415

    assert RestProvider.__name__ == "RestProvider"
    assert fuyao_source.to_thscode("600519") == "600519.SH"
    assert fuyao_source.to_thscode("000001") == "000001.SZ"
    assert fuyao_source.to_thscode("830799") == "830799.BJ"
    assert fuyao_source.to_thscode("920001") == "920001.BJ"
    assert fuyao_source.to_thscode("510300.SH") == "510300.SH"
    assert fuyao_source.to_thscode("510300") == "510300.SH"
    with pytest.raises(fuyao_source.MarketDataMiss):
        fuyao_source.to_thscode("ABC")


async def test_sdk_historical_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    provider = FakeSdkProvider()
    adapter = fuyao_source.FuyaoAdapter(
        MarketKey.A_SHARE,
        MARKET_INFO[MarketKey.A_SHARE],
        provider=provider,
    )
    response = await adapter.kline(
        "000001",
        Period.D1,
        limit=2,
        start="2026-11-01",
        end="2026-11-14",
        adjust="qfq",
    )
    assert response.source == "fuyao:sdk:historical"
    assert response.adjust == "qfq"
    assert [bar.time for bar in response.bars] == ["2026-11-12T00:00", "2026-11-13T00:00"]
    assert response.bars[-1].close == 10.9
    assert provider.calls[0]["thscode"] == "000001.SZ"
    assert provider.calls[0]["adjust"] == "forward"
    assert provider.calls[0]["interval"] == "1d"


async def test_unsupported_period_falls_through_as_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    adapter = fuyao_source.FuyaoAdapter(
        MarketKey.A_SHARE,
        MARKET_INFO[MarketKey.A_SHARE],
        provider=FakeSdkProvider(),
    )
    with pytest.raises(fuyao_source.MarketDataMiss):
        await adapter.kline("000001", Period.M5)


def test_request_window_keeps_small_limit_compact() -> None:
    start_ms, end_ms = fuyao_source._request_window(limit=2, start=None, end="2026-11-26")
    span_days = (end_ms - start_ms) / 86_400_000
    assert 20 <= span_days <= 35


async def test_quote_yields_to_realtime_in_auto_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    monkeypatch.setattr(settings, "market_data_source", "auto")
    monkeypatch.setattr(settings, "market_source_a_share", "inherit")
    monkeypatch.setattr(settings, "market_data_fallback", True)
    monkeypatch.setattr(settings, "akshare_enabled", True)

    adapter = fuyao_source.FuyaoAdapter(
        MarketKey.A_SHARE,
        MARKET_INFO[MarketKey.A_SHARE],
    )
    with pytest.raises(fuyao_source.MarketDataMiss):
        await adapter.quote("000001")
