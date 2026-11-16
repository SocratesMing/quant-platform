from __future__ import annotations

import asyncio

import pytest

from app.schemas.market import MarketKey, OrderBookLevel, OrderBookResponse, QuoteSnapshot
from app.services.market.quote_hub import QuoteHub


async def test_quote_hub_fetches_union_once_for_multiple_clients() -> None:
    calls: list[tuple[MarketKey, list[str]]] = []

    async def loader(market: MarketKey, symbols: list[str]) -> list[QuoteSnapshot]:
        calls.append((market, list(symbols)))
        return [
            QuoteSnapshot(market=market, symbol=symbol, price=10.0, source="test")
            for symbol in symbols
        ]

    hub = QuoteHub(loader=loader, min_interval=0.01, max_interval=0.05)
    first = hub.register(
        interval=0.02,
        subscriptions={MarketKey.A_SHARE: ["600519"]},
    )
    second = hub.register(
        interval=0.02,
        subscriptions={MarketKey.A_SHARE: ["600519", "000001"]},
    )
    try:
        first_frame = await asyncio.wait_for(first.queue.get(), timeout=0.3)
        second_frame = await asyncio.wait_for(second.queue.get(), timeout=0.3)

        assert calls
        assert calls[0] == (MarketKey.A_SHARE, ["600519", "000001"])
        assert [item["symbol"] for item in first_frame["data"]] == ["600519"]
        assert {item["symbol"] for item in second_frame["data"]} == {"600519", "000001"}
    finally:
        hub.unregister(first)
        hub.unregister(second)
        await hub.stop()


async def test_quote_hub_only_pushes_changed_orderbooks() -> None:
    bid_price = 9.9

    async def book_loader(
        market: MarketKey,
        symbol: str,
        depth: int,
    ) -> OrderBookResponse:
        return OrderBookResponse(
            market=market,
            symbol=symbol,
            bids=[OrderBookLevel(level=1, price=bid_price, volume=100)],
            asks=[OrderBookLevel(level=1, price=bid_price + 0.1, volume=120)],
            bids_volume=100,
            asks_volume=120,
            spread=0.1,
            source="test",
        )

    hub = QuoteHub(
        loader=lambda _market, _symbols: asyncio.sleep(0, result=[]),
        book_loader=book_loader,
        min_interval=0.01,
        max_interval=0.05,
    )
    client = hub.register(
        interval=0.02,
        subscriptions={},
        orderbooks={MarketKey.A_SHARE: {"600519": 1}},
    )
    try:
        first = await asyncio.wait_for(client.queue.get(), timeout=0.3)
        assert first["type"] == "orderbook"
        assert first["data"][0]["bids"][0]["price"] == 9.9

        with pytest.raises(TimeoutError):
            await asyncio.wait_for(client.queue.get(), timeout=0.04)

        bid_price = 10.0
        changed = await asyncio.wait_for(client.queue.get(), timeout=0.3)
        assert changed["data"][0]["bids"][0]["price"] == 10.0
    finally:
        hub.unregister(client)
        await hub.stop()
