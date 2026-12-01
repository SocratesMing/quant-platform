"""行情中心服务层：聚合六大市场、统一缓存与错误语义。"""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.core.cache import cache
from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import (
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.catalog import MARKET_INFO, SYMBOL_CATALOG, search_catalog
from app.services.market.market_time import normalize_market_time, utc_now_iso
from app.services.market.registry import (
    datasource_overview,
    get_adapter,
    get_live_adapter,
    get_remote_adapter,
)
from app.services.market.symbols import symbol_cache
from app.services.market.synthetic import catalog_symbols
from app.services.market.trading_calendar import daily_data_state, market_is_open


def normalize_symbols(symbols: list[str] | str) -> list[str]:
    """兼容 `symbols=a,b` 与 `symbols=a&symbols=b` 两种前端传参方式。"""
    raw = [symbols] if isinstance(symbols, str) else list(symbols)
    flat = [item.strip() for group in raw for item in str(group).split(",") if item.strip()]
    seen: set[str] = set()
    unique: list[str] = []
    for item in flat:
        if item.upper() in seen:
            continue
        seen.add(item.upper())
        unique.append(item)
    return unique


class MarketService:
    """对外统一入口，屏蔽数据源差异。"""

    def list_markets(self) -> list[MarketInfo]:
        infos = []
        for key, info in MARKET_INFO.items():
            enriched = info.model_copy()
            enriched.default_symbols = enriched.default_symbols or [
                item.symbol for item in SYMBOL_CATALOG.get(key, [])[:5]
            ]
            infos.append(enriched)
        return infos

    def get_market(self, market: MarketKey | str) -> MarketInfo:
        return MARKET_INFO[MarketKey(market)]

    async def search(
        self,
        keyword: str,
        market: MarketKey | None = None,
        limit: int = 20,
    ) -> list[SymbolInfo]:
        key = cache.make_key("market:search", keyword=keyword, market=market, limit=limit)

        async def factory() -> list[SymbolInfo]:
            text = keyword.strip()
            # 本地标的字典优先：输入部分内容即可毫秒级筛选
            local = symbol_cache.search(text, market, limit)
            if local:
                return local
            if market is not None:
                adapter = get_adapter(market)
                try:
                    return await adapter.search(text, limit)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("搜索 {} 失败：{}", market.value, exc)
                    return search_catalog(market, text, limit)

            # 跨市场搜索：并发拉取，任一市场失败不影响整体
            markets = list(MARKET_INFO.keys())
            tasks = [get_adapter(item).search(text, limit) for item in markets]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            merged: list[SymbolInfo] = []
            for item, outcome in zip(markets, results, strict=True):
                if isinstance(outcome, BaseException):
                    logger.warning("跨市场搜索 {} 失败：{}", item.value, outcome)
                    merged.extend(search_catalog(item, text, limit))
                    continue
                merged.extend(outcome)
            # 精确匹配优先，其次按市场顺序
            order = {name: index for index, name in enumerate(MARKET_INFO)}
            upper = text.upper()
            merged.sort(
                key=lambda sym: (
                    0 if sym.symbol.upper() == upper else 1 if sym.symbol.upper().startswith(upper) else 2,
                    order.get(sym.market, 99),
                )
            )
            return merged[:limit]

        return await cache.get_or_set(key, settings.symbol_cache_ttl, factory)

    async def kline(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str = Period.D1,
        limit: int | None = None,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
        *,
        allow_simulated: bool = True,
        allow_local: bool = False,
    ) -> KlineResponse:
        key_market = MarketKey(market)
        key_period = Period(period)
        limit = limit or settings.default_kline_limit
        cache_key = cache.make_key(
            "market:kline",
            market=key_market.value,
            symbol=symbol,
            period=key_period.value,
            limit=limit,
            start=start,
            end=end,
            adjust=adjust,
            allow_simulated=allow_simulated,
            allow_local=allow_local,
        )

        async def factory() -> KlineResponse:
            if key_market is MarketKey.FUTURES:
                adapter = (
                    get_live_adapter(key_market)
                    if allow_local
                    else get_adapter(key_market)
                )
            else:
                adapter = (
                    get_adapter(key_market)
                    if allow_simulated
                    else get_live_adapter(key_market)
                )
            response = await adapter.kline(symbol, key_period, limit, start, end, adjust)
            response.bars = response.bars[-limit:]
            if response.bars:
                response.data_as_of = normalize_market_time(
                    key_market,
                    response.data_as_of or response.bars[-1].time,
                )
            response.fetched_at = utc_now_iso()
            if key_period is Period.D1:
                response.freshness = daily_data_state(
                    key_market,
                    response.data_as_of,
                )
            return response

        # 分钟级数据缓存时间更短；配合 stale-while-revalidate 避免重进详情页长时间转圈
        is_daily = key_period in (Period.D1, Period.W1, Period.MON1)
        ttl = settings.kline_cache_ttl if is_daily else 15.0
        stale_ttl = 300.0 if is_daily else 60.0
        tags = {f"dataset:{key_market.value}:{symbol}:{key_period.value}:{adjust}"}
        return await cache.get_or_set(cache_key, ttl, factory, stale_ttl=stale_ttl, tags=tags)

    async def remote_kline(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str = Period.D1,
        limit: int | None = None,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        """统一远程 K 线拉取入口（跳过本地库，遵循全局/分市场数据源路由），供同步与入库调用。"""
        key_market = MarketKey(market)
        key_period = Period(period)
        effective_limit = limit or settings.default_kline_limit
        adapter = get_remote_adapter(key_market)
        response = await adapter.kline(symbol, key_period, effective_limit, start, end, adjust)
        response.bars = response.bars[-effective_limit:]
        if response.bars:
            response.data_as_of = normalize_market_time(
                key_market,
                response.data_as_of or response.bars[-1].time,
            )
        response.fetched_at = utc_now_iso()
        if key_period is Period.D1:
            response.freshness = daily_data_state(key_market, response.data_as_of)
        return response

    async def snapshot(self, market: MarketKey | str, limit: int = 5) -> dict[str, object]:
        """统一市场默认品种快照入口，复用批量报价通道与缓存。"""
        key_market = MarketKey(market)
        symbols = catalog_symbols(key_market)[:limit]
        codes = [item.symbol for item in symbols] or self.get_market(key_market).default_symbols[:limit]
        quotes = await self.quotes(key_market, codes)
        return {
            "market": key_market.value,
            "count": len(quotes),
            "quotes": [item.model_dump() for item in quotes],
        }

    async def spot_frame(
        self,
        market: MarketKey | str,
        symbols: list[str] | None = None,
    ):
        """统一市场级快照表入口（行情中心情绪与榜单复用）。"""
        key_market = MarketKey(market)
        return await get_adapter(key_market).spot_frame(symbols)

    def routing_overview(self) -> dict[str, object]:
        """统一数据源配置与六大市场实时路由状态。"""
        return datasource_overview()

    async def quote(self, market: MarketKey | str, symbol: str) -> QuoteSnapshot:
        key_market = MarketKey(market)
        cache_key = cache.make_key("market:quote", market=key_market.value, symbol=symbol)

        async def factory() -> QuoteSnapshot:
            snapshot = await get_adapter(key_market).quote(symbol)
            snapshot.data_as_of = normalize_market_time(key_market, snapshot.data_as_of)
            snapshot.fetched_at = utc_now_iso()
            snapshot.freshness = daily_data_state(key_market, snapshot.data_as_of)
            if (
                settings.data_mode != "sim"
                and snapshot.status == "trading"
                and key_market
                in (
                    MarketKey.A_SHARE,
                    MarketKey.HK_STOCK,
                    MarketKey.US_STOCK,
                    MarketKey.FOREX,
                )
                and not market_is_open(key_market)
            ):
                snapshot.status = "close"
            return snapshot

        is_open = market_is_open(key_market)
        ttl = settings.quote_cache_ttl if is_open else max(settings.quote_cache_ttl, 60.0)
        stale_ttl = 30.0 if is_open else 600.0
        return await cache.get_or_set(
            cache_key,
            ttl,
            factory,
            stale_ttl=stale_ttl,
            tags={f"quote:{key_market.value}:{symbol}"},
        )

    async def quotes(self, market: MarketKey | str, symbols: list[str] | str) -> list[QuoteSnapshot]:
        key_market = MarketKey(market)
        codes = normalize_symbols(symbols)
        tasks = [self.quote(key_market, symbol) for symbol in codes]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        snapshots: list[QuoteSnapshot] = []
        for symbol, outcome in zip(codes, results, strict=True):
            if isinstance(outcome, BaseException):
                logger.warning("获取 {} {} 快照失败：{}", key_market.value, symbol, outcome)
                empty = QuoteSnapshot.empty(key_market, symbol)
                empty.status = "error"
                empty.fetched_at = utc_now_iso()
                empty.extra = {"error": str(outcome)}
                snapshots.append(empty)
                continue
            snapshots.append(outcome)
        return snapshots

    async def orderbook(self, market: MarketKey | str, symbol: str, depth: int = 5) -> OrderBookResponse:
        key_market = MarketKey(market)
        cache_key = cache.make_key(
            "market:orderbook", market=key_market.value, symbol=symbol, depth=depth
        )

        async def factory() -> OrderBookResponse:
            response = await get_adapter(key_market).orderbook(symbol, depth)
            response.data_as_of = normalize_market_time(key_market, response.data_as_of)
            response.fetched_at = utc_now_iso()
            response.freshness = daily_data_state(key_market, response.data_as_of)
            return response

        is_open = market_is_open(key_market)
        ttl = settings.orderbook_cache_ttl if is_open else max(settings.orderbook_cache_ttl, 60.0)
        stale_ttl = 15.0 if is_open else 600.0
        return await cache.get_or_set(
            cache_key,
            ttl,
            factory,
            stale_ttl=stale_ttl,
        )

    def overview(self) -> dict[str, object]:
        """首页概览：市场数量、品种数量、数据源状态、缓存状态。"""
        return {
            "markets": len(MARKET_INFO),
            "symbols": sum(len(items) for items in SYMBOL_CATALOG.values()),
            "data_mode": settings.data_mode,
            "cache": cache.stats(),
            "server_time": datetime.now().isoformat(timespec="seconds"),
        }


market_service = MarketService()
