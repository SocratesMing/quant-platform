"""统一行情数据源选择、分市场覆盖与统一拉取入口测试。"""

from __future__ import annotations

import httpx
import pandas as pd
import pytest

from app.core.config import settings
from app.core.secrets import SecretBox
from app.schemas.market import (
    KlineBar,
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.appconfig import store as store_module
from app.services.market.base import MarketAdapter
from app.services.market.chain import ChainAdapter
from app.services.market.catalog import MARKET_INFO
from app.services.market.registry import (
    _chain_for,
    datasource_overview,
    get_remote_adapter,
    reset_adapters,
)
from app.services.market.service import market_service


class DummyAdapter(MarketAdapter):
    def __init__(self, market: MarketKey, info: MarketInfo, name: str) -> None:
        super().__init__(market, info)
        self.name = name

    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        del keyword, limit
        return []

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        del period, start, end, adjust
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            period=Period.D1,
            source=f"{self.name}:kline",
            bars=[
                KlineBar(
                    time="2026-11-25T00:00",
                    open=10.0,
                    high=11.0,
                    low=9.5,
                    close=10.8,
                    volume=1000,
                )
            ][-limit:],
        )

    async def quote(self, symbol: str) -> QuoteSnapshot:
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            name=f"{symbol}-name",
            price=10.8,
            prev_close=10.0,
            change=0.8,
            change_pct=8.0,
            source=f"{self.name}:quote",
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        del depth
        return OrderBookResponse(market=self.market, symbol=symbol, source=f"{self.name}:book")

    async def spot_frame(self, symbols=None):  # noqa: ANN001, ANN201
        del symbols
        frame = pd.DataFrame(
            [{"symbol": "AAPL", "name": "Apple", "price": 220.0, "change_pct": 1.5, "amount": 1e9}]
        )
        return frame, f"{self.name}:spot"


@pytest.fixture
def patched_sources(monkeypatch: pytest.MonkeyPatch):
    from app.services.market import registry

    monkeypatch.setattr(settings, "store_enabled", True)
    monkeypatch.setattr(settings, "data_mode", "live")
    monkeypatch.setattr(settings, "market_data_source", "auto")
    monkeypatch.setattr(settings, "market_data_fallback", True)
    monkeypatch.setattr(settings, "market_source_a_share", "inherit")
    monkeypatch.setattr(settings, "market_source_us_stock", "inherit")
    monkeypatch.setattr(
        registry.akshare_source,
        "build",
        lambda market, info: DummyAdapter(market, info, "akshare"),
    )

    def fake_named_providers(market: MarketKey, info: MarketInfo):
        if market is MarketKey.A_SHARE:
            return [("fuyao", DummyAdapter(market, info, "fuyao"))]
        if market is MarketKey.US_STOCK:
            return [
                ("polygon", DummyAdapter(market, info, "polygon")),
                ("ib", DummyAdapter(market, info, "ib")),
            ]
        return []

    monkeypatch.setattr(registry, "build_named_providers", fake_named_providers)
    reset_adapters()
    yield
    reset_adapters()


def test_global_primary_source_ordering_and_strict_mode(
    patched_sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    # auto: 增强源优先，akshare 兜底
    auto_a = _chain_for(MarketKey.A_SHARE).providers()
    assert auto_a["quote"] == ["fuyao", "akshare", "local"]

    # 选 akshare 为全局主源 + 允许降级
    monkeypatch.setattr(settings, "market_data_source", "akshare")
    ak_a = _chain_for(MarketKey.A_SHARE).providers()
    assert ak_a["quote"] == ["akshare", "fuyao", "local"]
    assert get_remote_adapter(MarketKey.A_SHARE).providers()["kline"] == ["akshare", "fuyao"]

    # 严格模式（不降级）
    monkeypatch.setattr(settings, "market_data_fallback", False)
    strict_a = _chain_for(MarketKey.A_SHARE).providers()
    assert strict_a["quote"] == ["akshare", "local"]
    assert get_remote_adapter(MarketKey.A_SHARE).providers()["kline"] == ["akshare"]

    # 全局选 fuyao 时，A 股只走 fuyao，但美股（不支持 fuyao）自动使用其可用链
    monkeypatch.setattr(settings, "market_data_source", "fuyao")
    assert get_remote_adapter(MarketKey.A_SHARE).providers()["kline"] == ["fuyao"]
    assert get_remote_adapter(MarketKey.US_STOCK).providers()["kline"] == [
        "polygon",
        "ib",
        "akshare",
    ]


def test_per_market_override_takes_precedence(
    patched_sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "market_data_source", "akshare")
    monkeypatch.setattr(settings, "market_source_us_stock", "ib")
    monkeypatch.setattr(settings, "market_data_fallback", True)

    us_remote = get_remote_adapter(MarketKey.US_STOCK).providers()["kline"]
    a_remote = get_remote_adapter(MarketKey.A_SHARE).providers()["kline"]

    assert us_remote == ["ib", "polygon", "akshare"]
    assert a_remote == ["akshare", "fuyao"]


async def test_chain_spot_frame_and_unified_service_methods(
    patched_sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "market_data_source", "polygon")
    reset_adapters()

    frame, source = await market_service.spot_frame(MarketKey.US_STOCK)
    assert not frame.empty
    assert source == "polygon:spot"

    remote = await market_service.remote_kline(MarketKey.US_STOCK, "AAPL", Period.D1, limit=5)
    assert remote.source == "polygon:kline"
    assert len(remote.bars) == 1

    snap = await market_service.snapshot(MarketKey.US_STOCK, limit=2)
    assert snap["market"] == "us_stock"
    assert snap["count"] == 2
    assert snap["quotes"][0]["source"] == "polygon:quote"


async def test_settings_endpoint_persists_datasource_selection(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api.v1.settings as settings_api
    from app.main import app

    box = SecretBox(tmp_path / ".settings.key", "unit-test-datasource-key")
    fresh = store_module.AppConfigStore(tmp_path / "settings.json", box)
    fresh.load()
    fresh.apply()
    monkeypatch.setattr(store_module, "app_config", fresh)
    monkeypatch.setattr(settings_api, "app_config", fresh)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        res = await client.put(
            "/settings",
            json={
                "values": {
                    "datasource.primary": "akshare",
                    "datasource.fallback": False,
                    "datasource.market.a_share": "fuyao",
                }
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["datasource"]["primary"] == "akshare"
        assert body["datasource"]["fallback"] is False
        a_share = next(item for item in body["datasource"]["markets"] if item["market"] == "a_share")
        assert a_share["selected_source"] == "fuyao"
        assert a_share["override_source"] == "fuyao"

        info = (await client.get("/system/info")).json()
        assert info["primary_data_source"] == "akshare"
        assert info["data_source_fallback"] is False

    overview = datasource_overview()
    assert overview["primary"] == "akshare"
    assert overview["fallback"] is False
