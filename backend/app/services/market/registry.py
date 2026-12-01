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
from app.services.market.providers import (
    PROVIDER_META,
    build_named_providers,
    provider_label,
    provider_status,
    provider_supports_market,
)
from app.services.market.store import get_store
from app.services.market.synthetic import SimulatedAdapter


def market_override_source(market: MarketKey) -> str:
    """读取单市场配置覆盖值（inherit 表示跟随全局主数据源）。"""
    attr = f"market_source_{market.value}"
    return str(getattr(settings, attr, "inherit") or "inherit")


def resolve_market_source(market: MarketKey) -> str:
    """解析某市场最终生效的主数据源策略（auto / akshare / fuyao / oanda / polygon / ib）。"""
    override = market_override_source(market)
    if override and override != "inherit":
        return override
    return str(getattr(settings, "market_data_source", "auto") or "auto")


def _ordered_remote_adapters(market: MarketKey, info) -> list[MarketAdapter]:
    """根据设置页选择的数据源策略，构建某市场的统一远程取数链。"""
    akshare = akshare_source.build(market, info)
    named_providers: list[tuple[str, MarketAdapter]] = (
        [] if market is MarketKey.FUTURES else build_named_providers(market, info)
    )
    providers = [adapter for _key, adapter in named_providers]
    selected = resolve_market_source(market)
    allow_fallback = bool(getattr(settings, "market_data_fallback", True))

    if selected == "auto":
        return providers + ([akshare] if akshare else [])

    if selected == "akshare":
        chain: list[MarketAdapter] = [akshare] if akshare else []
        if allow_fallback:
            chain.extend(providers)
        return chain

    # 指定了第三方增强源（fuyao / oanda / polygon / ib）
    if not provider_supports_market(selected, market):
        # 该市场不支持所选全局主源（例如全局选 Fuyao 但请求美股）：自动回落到该市场默认链路
        return providers + ([akshare] if akshare else [])

    primary = [adapter for key, adapter in named_providers if key == selected]
    others = [adapter for key, adapter in named_providers if key != selected]
    if primary:
        if not allow_fallback:
            return primary
        return primary + others + ([akshare] if akshare else [])

    # 所选主源未配置密钥或暂不可用
    if not allow_fallback:
        return []
    return others + ([akshare] if akshare else [])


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

    async def spot_frame(self, symbols: Sequence[str] | None = None):
        try:
            frame, source = await self.primary.spot_frame(symbols)
            if frame is not None and not frame.empty:
                return frame, source
        except Exception as exc:  # noqa: BLE001
            self._degrade(exc, "spot_frame")
        frame, _source = await self.fallback.spot_frame(symbols)
        return frame, "sim(降级自实时链路)"

    def _degrade(self, exc: Exception, action: str) -> None:
        self._degraded = True
        self.last_error = f"{action}: {exc}"
        logger.warning("[{}] {} 降级：{}", self.market.value, action, exc)


def _chain_for(
    market: MarketKey,
    *,
    include_local_history: bool = False,
) -> ChainAdapter:
    info = MARKET_INFO[market]
    store = get_store() if settings.store_enabled else None
    remote = _ordered_remote_adapters(market, info)
    local = (
        LocalStoreAdapter(market, info, store, allow_simulated_source=False)
        if store is not None
        else None
    )

    if market is MarketKey.FUTURES:
        history_chain = (
            ([local] if local else []) + remote
            if include_local_history
            else remote
        )
        return ChainAdapter(
            market,
            info,
            kline_chain=history_chain,
            quote_chain=remote,
            search_chain=remote,
            orderbook_chain=remote,
            store=store,
        )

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
    """返回不含合成兜底的链；期货回测允许读取本地历史。"""
    key = MarketKey(market)
    adapter = _LIVE_ADAPTERS.get(key)
    if adapter is None:
        adapter = _chain_for(key, include_local_history=True)
        _LIVE_ADAPTERS[key] = adapter
    return adapter


def get_remote_adapter(market: MarketKey | str) -> MarketAdapter:
    """跳过本地库的取数链路，供「下载历史数据入库」使用，复用统一数据源路由。"""
    key = MarketKey(market)
    info = MARKET_INFO[key]
    chain = _ordered_remote_adapters(key, info)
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
    """每个市场的链路组成、当前选择数据源 + 是否已降级，用于设置页与 /system 接口。"""
    details: list[dict[str, object]] = []
    status_list = provider_status()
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
        quote_chain = providers.get("quote") or []
        effective = (
            "sim"
            if settings.data_mode == "sim"
            else next((item for item in quote_chain if item != "local"), quote_chain[0] if quote_chain else "none")
        )
        details.append(
            {
                "market": key.value,
                "name": info.name,
                "adapter": adapter.name,
                "selected_source": resolve_market_source(key),
                "override_source": market_override_source(key),
                "effective_source": effective,
                "fallback": bool(getattr(settings, "market_data_fallback", True)),
                "chains": providers,
                "degraded": degraded,
                "last_error": last_error,
                "configured_providers": [
                    item["key"] for item in status_list if info.key.value in item["markets"]
                ],
                "available_providers": [
                    item["key"]
                    for item in status_list
                    if item["available"] and info.key.value in item["markets"]
                ],
            }
        )
    return details


def datasource_overview() -> dict[str, object]:
    """统一数据源概览：全局主数据源、降级策略、各通道状态与六大市场路由链。"""
    primary = str(getattr(settings, "market_data_source", "auto") or "auto")
    return {
        "data_mode": settings.data_mode,
        "primary": primary,
        "primary_label": provider_label(primary),
        "fallback": bool(getattr(settings, "market_data_fallback", True)),
        "store_enabled": settings.store_enabled,
        "history_start_date": settings.history_start_date,
        "auto_meta": PROVIDER_META["auto"],
        "providers": provider_status(),
        "markets": adapter_detail(),
    }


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
