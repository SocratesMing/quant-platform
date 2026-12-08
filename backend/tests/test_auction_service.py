from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.market.auction import (
    AuctionSnapshotError,
    FuyaoAuctionService,
    supports_auction,
)


class FakeProvider:
    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.status = "final" if ready else "not_ready"
        self.calls: list[tuple[str, dict]] = []

    def _request(self, path: str, params: dict) -> dict:
        self.calls.append((path, params))
        symbols = [item for item in params["thscodes"].split(",") if item]
        if not self.ready:
            return {"data_status": self.status, "item": []}
        return {
            "timestamp": 1_764_000_000_000,
            "data_status": self.status,
            "item": [
                {
                    "thscode": symbol,
                    "ticker": symbol.split(".")[0],
                    "name": symbol,
                    "auction_price": 10.0,
                    "auction_pct": 1.0,
                    "auction_volume": 1000,
                    "auction_amount": 10_000,
                    "auction_unmatched": 10,
                    "auction_turnover_pct": 0.1,
                    "auction_yesterday_ratio_pct": 80,
                    "auction_volume_ratio": 1.2,
                    "pre_close_price": 9.9,
                    "open_price": 10.0,
                    "last_price": 10.0,
                    "float_market_cap": 20_000_000_000,
                }
                for symbol in symbols
            ],
        }


def test_auction_service_batches_at_fuyao_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    provider = FakeProvider()
    service = FuyaoAuctionService()
    symbols = [f"{index:06d}" for index in range(101)]
    result = service.fetch_sync(symbols, provider=provider)
    assert len(result) == 101
    assert [len(call[1]["thscodes"].split(",")) for call in provider.calls] == [100, 1]
    assert provider.calls[0][0] == "/api/a-share/auction/snapshot"
    assert provider.calls[0][1]["stage"] == "final"


def test_auction_service_maps_shenzhen_etf_thscode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """159xxx 深市 ETF 必须在请求 Fuyao 前转换为 .SZ。"""
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    provider = FakeProvider()
    service = FuyaoAuctionService()

    result = service.fetch_sync(["159509"], provider=provider)

    assert provider.calls[0][1]["thscodes"] == "159509.SZ"
    assert result["159509"].thscode == "159509.SZ"


def test_auction_service_rejects_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    service = FuyaoAuctionService()
    with pytest.raises(AuctionSnapshotError, match="not_ready"):
        service.fetch_sync(["600000"], provider=FakeProvider(ready=False))


def test_ready_auction_snapshot_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fuyao_api_key", "test-key")
    provider = FakeProvider()
    service = FuyaoAuctionService()
    first = service.fetch_sync(["600000"], provider=provider)
    second = service.fetch_sync(["600000"], provider=provider)
    assert first["600000"].auction_price == second["600000"].auction_price == 10.0
    assert len(provider.calls) == 1


def test_supports_auction_only_for_stocks() -> None:
    """Fuyao 竞价快照只覆盖股票；ETF / 基金必须走行情价兜底。"""
    assert supports_auction("300054")
    assert supports_auction("600176.SH")
    assert supports_auction("000001")
    assert not supports_auction("159509")
    assert not supports_auction("513100.SH")
    assert not supports_auction("588000")
    assert not supports_auction("510300")
