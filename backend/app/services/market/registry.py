"""行情适配器注册表。

每个市场的取数链路：

    历史/K 线：本地库 → 第三方源(OANDA/Polygon/IB) → akshare（内置主通道）
    实时快照 ：第三方源 → akshare → 本地库（兜底，标记 stale）
    搜索     ：第三方源 → akshare → 本地库 → 内置目录

data_mode:
- live: 只用真实链路（任一步失败即报错，便于暴露数据问题）
- sim : 只用合成行情
- auto: 真实链路优先，全部失败则降级为合成行情
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import (
    KlineResponse,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market import akshare_source
from app.services.market.base import MarketAdapter
from app.services.market.catalog import MARKET_INFO
from app.services.market.chain import ChainAdapter
from app.services.market.local_source import LocalStoreAdapter
from app.services.market.providers import build_providers, provider_status
from app.services.market.store import get_store
from app.services.market.synthetic import SimulatedAdapter


class ResilientAdapter(MarketAdapter):
    """主链路 + 合成行情兜底（auto 模式）。"""

    name = "chain+sim"

    def __init__(self, primary: MarketAdapter, fallback: MarketAdapter) -> None:
        super().__init__(primary.market, primary.info)
        self.primary = primary
        self.fallback = fallback
        self._degraded = False
        self.last_error = ""

    @property
    def degraded(self) -> bool:
        return self._degraded

    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        try:
            results = await self.primary.search(keyword, limit)
            if results:
                return results
        except Exception as exc:  # noqa: BLE001
            self._degrade(exc, "search")
        return await self.fallback.search(keyword, limit)

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        try:
            response = await self.primary.kline(symbol, period, limit, start, end, adjust)
            if response.bars:
                return response
        except Exception as exc:  # noqa: BLE001
            self._degrade(exc, f"kline {symbol}")
        response = await self.fallback.kline(symbol, period, limit, start, end, adjust)
        response.source = "sim(降级自实时链路)"
        return response

    async def quote(self, symbol: str) -> QuoteSnapshot:
        try:
            snapshot = await self.primary.quote(symbol)
            if snapshot.price > 0:
                return snapshot
        except Exception as exc:  # noqa: BLE001
            self._degrade(exc, f"quote {symbol}")
        snapshot = await self.fallback.quote(symbol)
        snapshot.source = "sim(降级自实时链路)"
        return snapshot

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        try:
            book = await self.primary.orderbook(symbol, depth)
            if book.bids and book.asks:
                return book
        except Exception as exc:  # noqa: BLE001
            self._degrade(exc, f"orderbook {symbol}")
        book = await self.fallback.orderbook(symbol, depth)
        book.source = "sim(降级自实时链路)"
        return book

    def _degrade(self, exc: Exception, action: str) -> None:
        self._degraded = True
        self.last_error = f"{action}: {exc}"
        logger.warning("[{}] {} 降级：{}", self.market.value, action, exc)


def _chain_for(market: MarketKey) -> ChainAdapter:
    info = MARKET_INFO[market]
    store = get_store() if settings.store_enabled else None
    providers: Sequence[MarketAdapter] = build_providers(market, info)
    akshare = akshare_source.build(market, info)
    local = (
        LocalStoreAdapter(market, info, store, allow_simulated_source=False)
        if store is not None
        else None
    )

    remote: list[MarketAdapter] = list(providers) + ([akshare] if akshare else [])
    history: list[MarketAdapter] = ([local] if local else []) + remote
    quote_chain: list[MarketAdapter] = remote + ([local] if local else [])
    search_chain: list[MarketAdapter] = remote + ([local] if local else [])
    book_chain: list[MarketAdapter] = remote

    return ChainAdapter(
        market,
        info,
        kline_chain=history,
        quote_chain=quote_chain,
        search_chain=search_chain,
        orderbook_chain=book_chain,
        store=store,
    )


_ADAPTERS: dict[MarketKey, MarketAdapter] = {}
_LIVE_ADAPTERS: dict[MarketKey, ChainAdapter] = {}


def _build(market: MarketKey) -> MarketAdapter:
    info = MARKET_INFO[market]
    simulated = SimulatedAdapter(market, info)
    if settings.data_mode == "sim":
        return simulated
    chain = _chain_for(market)
    if settings.data_mode == "live":
        return chain
    return ResilientAdapter(chain, simulated)


def get_adapter(market: MarketKey | str) -> MarketAdapter:
    key = MarketKey(market)
    adapter = _ADAPTERS.get(key)
    if adapter is None:
        adapter = _build(key)
        _ADAPTERS[key] = adapter
    return adapter


def get_live_adapter(market: MarketKey | str) -> ChainAdapter:
    """返回不含合成兜底的链，供正式回测使用。"""
    key = MarketKey(market)
    adapter = _LIVE_ADAPTERS.get(key)
    if adapter is None:
        adapter = _chain_for(key)
        _LIVE_ADAPTERS[key] = adapter
    return adapter


def get_remote_adapter(market: MarketKey | str) -> MarketAdapter:
    """跳过本地库的取数链路，供「下载历史数据入库」使用。"""
    key = MarketKey(market)
    info = MARKET_INFO[key]
    providers = build_providers(key, info)
    akshare = akshare_source.build(key, info)
    chain: list[MarketAdapter] = list(providers) + ([akshare] if akshare else [])
    return ChainAdapter(
        key,
        info,
        kline_chain=chain,
        quote_chain=chain,
        search_chain=chain,
        orderbook_chain=chain,
        write_through=False,
    )


def adapter_detail() -> list[dict[str, object]]:
    """每个市场的链路组成 + 是否已降级，用于 /system 接口。"""
    details: list[dict[str, object]] = []
    for key, info in MARKET_INFO.items():
        adapter = get_adapter(key)
        providers: dict[str, list[str]] = {}
        degraded = False
        last_error = ""
        inner = getattr(adapter, "primary", adapter)
        if isinstance(inner, ChainAdapter):
            providers = inner.providers()
        degraded = bool(getattr(adapter, "degraded", False))
        last_error = str(getattr(adapter, "last_error", ""))
        details.append(
            {
                "market": key.value,
                "name": info.name,
                "adapter": adapter.name,
                "chains": providers,
                "degraded": degraded,
                "last_error": last_error,
                "configured_providers": [
                    item["key"] for item in provider_status() if info.key.value in item["markets"]
                ],
            }
        )
    return details


def available_adapters() -> dict[str, str]:
    return {key.value: get_adapter(key).name for key in MARKET_INFO}


def reset_adapters() -> None:
    """配置变更后（例如测试中切换 data_mode）重建适配器。"""
    _ADAPTERS.clear()
    _LIVE_ADAPTERS.clear()


async def warmup(markets: Sequence[MarketKey] | None = None) -> dict[str, str]:
    """并发预热各市场默认品种的日线，便于首屏更快。"""
    targets = list(markets or MARKET_INFO.keys())

    async def one(market: MarketKey) -> tuple[str, str]:
        symbol = MARKET_INFO[market].default_symbols[0]
        try:
            response = await get_adapter(market).kline(symbol, Period.D1, limit=30)
            return market.value, f"ok {len(response.bars)} bars ← {response.source}"
        except Exception as exc:  # noqa: BLE001
            return market.value, f"fail: {exc}"

    results = await asyncio.gather(*(one(market) for market in targets))
    return dict(results)
