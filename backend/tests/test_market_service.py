from __future__ import annotations

import pandas as pd
import pytest

from app.core.cache import cache
from app.schemas.market import MarketKey, Period
from app.services.market.service import market_service
from app.services.market.symbols import symbol_cache


@pytest.mark.parametrize("market", list(MarketKey))
async def test_kline_shape_for_every_market(market: MarketKey) -> None:
    symbol = market_service.get_market(market).default_symbols[0]
    response = await market_service.kline(market, symbol, Period.D1, limit=60)
    assert len(response.bars) == 60
    bar = response.bars[-1]
    assert bar.high >= bar.low
    assert bar.high >= max(bar.open, bar.close)
    assert bar.low <= min(bar.open, bar.close)
    assert bar.close > 0


@pytest.mark.parametrize("market", list(MarketKey))
async def test_quote_and_orderbook(market: MarketKey) -> None:
    symbol = market_service.get_market(market).default_symbols[0]
    quote = await market_service.quote(market, symbol)
    assert quote.price > 0
    assert quote.market is market

    book = await market_service.orderbook(market, symbol, depth=5)
    assert len(book.bids) == 5
    assert len(book.asks) == 5
    assert book.asks[0].price >= book.bids[0].price


async def test_search_returns_matches() -> None:
    results = await market_service.search("茅台", limit=5)
    assert results
    assert any("茅台" in item.name for item in results)


async def test_search_returns_all_prefix_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """前端输入「600」时要能一次拿到全部 600 开头的股票（不再被 20 条上限截断）。"""
    frame = pd.DataFrame(
        [
            {
                "market": "a_share",
                "symbol": f"600{index:03d}",
                "name": f"测试股票{index:03d}",
                "exchange": "SSE",
                "industry": "",
                "currency": "CNY",
                "source": "test",
                "updated_at": "2026-01-01T00:00:00",
            }
            for index in range(600)
        ]
    )
    # 真实标的缓存来自 akshare 并落盘，CI 没有这份本地数据；这里注入固定字典，
    # 只验证「前缀命中不被 limit 截断」这一行为。
    monkeypatch.setattr(symbol_cache, "load", lambda **_: frame)
    cache.invalidate("market:search")

    results = await market_service.search("600", MarketKey.A_SHARE, limit=1000)
    assert len(results) == 600
    assert all(item.symbol.startswith("600") for item in results)
    assert all(len(item.symbol) == 6 for item in results)


async def test_simulated_kline_is_deterministic() -> None:
    first = await market_service.kline(MarketKey.FOREX, "EURUSD", Period.H1, limit=50)
    second = await market_service.kline(MarketKey.FOREX, "EURUSD", Period.H1, limit=50)
    assert [bar.close for bar in first.bars] == [bar.close for bar in second.bars]
