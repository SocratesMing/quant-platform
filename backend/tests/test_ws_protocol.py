from __future__ import annotations

from app.api.v1.ws import (
    MAX_ORDERBOOKS_PER_CLIENT,
    MAX_SYMBOLS_PER_MARKET,
    _parse_orderbooks,
    _parse_subscriptions,
)
from app.schemas.market import MarketKey


def test_multi_market_subscription_parser_deduplicates_and_caps() -> None:
    subscriptions = _parse_subscriptions(
        [
            {
                "market": "a_share",
                "symbols": ["600519", "600519", *[f"{i:06d}" for i in range(80)]],
            },
            {"market": "futures", "symbols": "RB0,AU0"},
            {"market": "invalid", "symbols": ["X"]},
        ],
        fallback_market=MarketKey.US_STOCK,
    )

    assert subscriptions[MarketKey.A_SHARE][0] == "600519"
    assert len(subscriptions[MarketKey.A_SHARE]) == MAX_SYMBOLS_PER_MARKET
    assert subscriptions[MarketKey.FUTURES] == ["RB0", "AU0"]
    assert MarketKey.US_STOCK not in subscriptions


def test_orderbook_subscription_parser_caps_depth_and_count() -> None:
    books = _parse_orderbooks(
        [
            {"market": "a_share", "symbol": "600519", "depth": 99},
            {"market": "a_share", "symbol": "000001", "depth": "bad"},
            {"market": "futures", "symbol": "RB0", "depth": -3},
            *[
                {"market": "futures", "symbol": f"X{i}", "depth": 5}
                for i in range(20)
            ],
        ],
        fallback_market=MarketKey.US_STOCK,
    )

    assert books[MarketKey.A_SHARE]["600519"] == 10
    assert books[MarketKey.A_SHARE]["000001"] == 5
    assert books[MarketKey.FUTURES]["RB0"] == 1
    assert sum(len(items) for items in books.values()) == MAX_ORDERBOOKS_PER_CLIENT
