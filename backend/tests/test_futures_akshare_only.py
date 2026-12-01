from __future__ import annotations

import pandas as pd
import pytest

from app.core.config import settings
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
from app.services.market.base import MarketAdapter
from app.services.market.providers import PROVIDERS
from app.services.market.registry import _chain_for, get_remote_adapter, reset_adapters
from app.services.market.symbols import COLUMNS, SymbolCache


class StubAkshare(MarketAdapter):
    name = "akshare"

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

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
    ):
        del symbol, period, limit, start, end, adjust
        raise NotImplementedError

    async def quote(self, symbol: str) -> QuoteSnapshot:
        return QuoteSnapshot.empty(self.market, symbol)

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        del depth
        return OrderBookResponse(market=self.market, symbol=symbol)


@pytest.fixture(autouse=True)
def _akshare_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.market import registry

    monkeypatch.setattr(settings, "store_enabled", True)
    monkeypatch.setattr(
        registry.akshare_source,
        "build",
        lambda market, info: StubAkshare(market, info),
    )
    reset_adapters()
    yield
    reset_adapters()


def test_futures_live_chain_uses_only_akshare() -> None:
    chain = _chain_for(MarketKey.FUTURES, include_local_history=False)
    providers = chain.providers()

    assert providers["kline"] == ["akshare"]
    assert providers["quote"] == ["akshare"]
    assert providers["search"] == ["akshare"]
    assert providers["orderbook"] == ["akshare"]


def test_futures_backtest_chain_keeps_local_history_but_akshare_quotes() -> None:
    chain = _chain_for(MarketKey.FUTURES, include_local_history=True)
    providers = chain.providers()

    assert providers["kline"] == ["local", "akshare"]
    assert providers["quote"] == ["akshare"]


def test_ib_provider_no_longer_claims_futures() -> None:
    markets, _factory, _check = PROVIDERS["ib"]
    assert MarketKey.FUTURES not in markets


def test_futures_remote_ingest_adapter_uses_only_akshare() -> None:
    chain = get_remote_adapter(MarketKey.FUTURES)
    assert chain.providers()["kline"] == ["akshare"]


async def test_futures_symbol_refresh_uses_akshare_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = SymbolCache()

    async def akshare_frame() -> pd.DataFrame:
        return pd.DataFrame(
            [
                {"symbol": f"T{index}0", "name": f"测试{index}连续"}
                for index in range(20)
            ]
        )

    monkeypatch.setattr(cache, "_fetch_futures_akshare", akshare_frame)
    frame, source = await cache._fetch_futures()

    assert frame["symbol"].tolist()[0] == "T00"
    assert source == "akshare:futures_display_main_sina"


async def test_futures_market_service_separates_live_and_backtest_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.market import service as service_module

    calls: list[str] = []

    class Chain:
        def __init__(self, name: str) -> None:
            self.name = name

        async def kline(
            self,
            symbol: str,
            period: Period,
            limit: int,
            start: str | None,
            end: str | None,
            adjust: str,
        ) -> KlineResponse:
            del period, start, end, adjust
            calls.append(self.name)
            return KlineResponse(
                market=MarketKey.FUTURES,
                symbol=symbol,
                period=Period.D1,
                source=self.name,
                bars=[
                    KlineBar(
                        time="2026-11-25T00:00",
                        open=1,
                        high=2,
                        low=1,
                        close=2,
                    )
                ][-limit:],
            )

    live = Chain("akshare")
    history = Chain("local")
    monkeypatch.setattr(service_module, "get_adapter", lambda _market: live)
    monkeypatch.setattr(service_module, "get_live_adapter", lambda _market: history)

    await service_module.market_service.kline(
        MarketKey.FUTURES,
        "AKTEST0",
        Period.D1,
        limit=10,
    )
    await service_module.market_service.kline(
        MarketKey.FUTURES,
        "AKTEST0",
        Period.D1,
        limit=10,
        allow_local=True,
    )

    assert calls == ["akshare", "local"]


async def test_futures_refresh_replaces_legacy_direct_source_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "symbols_cache_file", tmp_path / "symbols.parquet")
    cache = SymbolCache()
    legacy = pd.DataFrame(
        [
            {
                "market": "futures",
                "symbol": "PR0",
                "name": "瓶片连续",
                "exchange": "CNF",
                "industry": "",
                "currency": "CNY",
                "source": "sina:futures-main-direct",
                "updated_at": "2026-11-25T14:16:56",
            }
        ],
        columns=COLUMNS,
    )
    cache._frame = legacy
    cache._persist(legacy)

    async def fake_fetch() -> tuple[pd.DataFrame, str]:
        return (
            pd.DataFrame(
                [
                    {"symbol": f"T{index}0", "name": f"测试{index}连续"}
                    for index in range(20)
                ]
            ),
            "akshare:futures_display_main_sina",
        )

    monkeypatch.setattr(cache, "_fetch_futures", fake_fetch)
    result = await cache.refresh([MarketKey.FUTURES])

    cached = cache.load(force=True)
    assert result["markets"]["futures"] == 20
    assert set(cached["source"]) == {"akshare:futures_display_main_sina"}
    assert "PR0" not in set(cached["symbol"])
