"""数据源优先级链：把多个 MarketAdapter 串成一条按序降级的链路。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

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
from app.services.market.base import MarketAdapter, MarketDataError, MarketDataMiss, synthetic_ladder
from app.services.market.health import health
from app.services.market.store import LocalDataStore


class ChainAdapter(MarketAdapter):
    """按优先级依次尝试子数据源，首个成功者胜出。

    - 每个子源独立熔断（连续失败进冷却，冷却期内跳过）；
    - 远程 K 线成功后可按配置写穿到本地库，让历史逐渐沉淀为可复现数据；
    - 全链路失败时抛出聚合错误，交由上层 `auto` 模式决定是否降级到合成行情。
    """

    name = "chain"

    def __init__(
        self,
        market: MarketKey,
        info: MarketInfo,
        *,
        kline_chain: Sequence[MarketAdapter] = (),
        quote_chain: Sequence[MarketAdapter] | None = None,
        search_chain: Sequence[MarketAdapter] | None = None,
        orderbook_chain: Sequence[MarketAdapter] | None = None,
        store: LocalDataStore | None = None,
        write_through: bool | None = None,
    ) -> None:
        super().__init__(market, info)
        self.kline_chain = list(kline_chain)
        self.quote_chain = list(quote_chain if quote_chain is not None else kline_chain)
        self.search_chain = list(search_chain if search_chain is not None else kline_chain)
        self.orderbook_chain = list(orderbook_chain if orderbook_chain is not None else kline_chain)
        self.store = store
        self.write_through = settings.store_write_through if write_through is None else write_through

    def providers(self) -> dict[str, list[str]]:
        return {
            "search": [item.name for item in self.search_chain],
            "kline": [item.name for item in self.kline_chain],
            "quote": [item.name for item in self.quote_chain],
            "orderbook": [item.name for item in self.orderbook_chain],
        }

    # ------------------------------------------------------------------ 工具
    def _health_key(self, child: MarketAdapter) -> str:
        """按市场隔离远程源健康度，避免期货/贵金属超时牵连 A 股链路；local 保持全局键兼容。"""
        if child.name == "local":
            return "adapter:local"
        return f"adapter:{self.market.value}:{child.name}"

    def _ordered(self, chain: Sequence[MarketAdapter]) -> list[MarketAdapter]:
        """健康的源优先；全部处于冷却期时仍按原顺序尝试一遍。"""
        healthy = [item for item in chain if health.is_healthy(self._health_key(item))]
        cooling = [item for item in chain if not health.is_healthy(self._health_key(item))]
        return healthy + cooling

    async def _write_through(self, response: KlineResponse) -> None:
        if not self.write_through or self.store is None or not response.bars:
            return
        if response.source.startswith("local"):
            return
        try:
            item = await asyncio.to_thread(
                self.store.write,
                self.market,
                response.symbol,
                response.period,
                response.bars,
                response.source,
                response.adjust,
            )
            response.revision = item.revision
        except Exception as exc:  # noqa: BLE001 - 写穿失败不影响本次行情返回
            logger.debug("写穿本地库失败 {} {}：{}", self.market.value, response.symbol, exc)

    # ------------------------------------------------------------------ 搜索
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        errors: list[str] = []
        for child in self._ordered(self.search_chain):
            try:
                results = await child.search(keyword, limit)
            except MarketDataMiss as exc:
                errors.append(f"{child.name}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                health.record(self._health_key(child), False, str(exc))
                errors.append(f"{child.name}: {exc}")
                continue
            if results:
                health.record(self._health_key(child), True)
                return results
            errors.append(f"{child.name}: 空结果")
        logger.debug("搜索全链路未命中 {} {}：{}", self.market.value, keyword, errors[-2:])
        return []

    # ------------------------------------------------------------------ K 线
    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        errors: list[str] = []
        for child in self._ordered(self.kline_chain):
            try:
                response = await child.kline(symbol, period, limit, start, end, adjust)
            except MarketDataMiss as exc:
                errors.append(f"{child.name}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                health.record(self._health_key(child), False, str(exc))
                errors.append(f"{child.name}: {exc}")
                continue
            if not response.bars:
                errors.append(f"{child.name}: 空数据")
                continue
            health.record(self._health_key(child), True)
            await self._write_through(response)
            return response
        raise MarketDataError(f"{self.market.value}/{symbol} 全链路取数失败：{' | '.join(errors[-3:])}")

    # ------------------------------------------------------------------ 快照
    async def quote(self, symbol: str) -> QuoteSnapshot:
        errors: list[str] = []
        for child in self._ordered(self.quote_chain):
            try:
                snapshot = await child.quote(symbol)
            except MarketDataMiss as exc:
                errors.append(f"{child.name}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                health.record(self._health_key(child), False, str(exc))
                errors.append(f"{child.name}: {exc}")
                continue
            if snapshot.price <= 0:
                errors.append(f"{child.name}: 价格无效")
                continue
            health.record(self._health_key(child), True)
            return snapshot
        raise MarketDataError(f"{self.market.value}/{symbol} 快照取数失败：{' | '.join(errors[-3:])}")

    # ------------------------------------------------------------------ 盘口
    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        for child in self._ordered(self.orderbook_chain):
            try:
                book = await child.orderbook(symbol, depth)
            except MarketDataMiss:
                continue
            except Exception as exc:  # noqa: BLE001
                health.record(self._health_key(child), False, str(exc))
                continue
            if book.bids and book.asks:
                health.record(self._health_key(child), True)
                return book
        # 所有子源都没有盘口，用快照派生，保证前端与下单测算可用
        snapshot = await self.quote(symbol)
        bids, asks, _ = synthetic_ladder(self.market, symbol, snapshot.price, depth)
        return OrderBookResponse(
            market=self.market,
            symbol=symbol,
            bids=bids,
            asks=asks,
            bids_volume=sum(item.volume for item in bids),
            asks_volume=sum(item.volume for item in asks),
            spread=round(asks[0].price - bids[0].price, 8) if bids and asks else 0.0,
            timestamp=snapshot.timestamp,
            data_as_of=snapshot.data_as_of,
            source=f"{snapshot.source}:derived",
        )

    # ------------------------------------------------------------------ 市场级快照
    async def spot_frame(self, symbols: Sequence[str] | None = None):
        """按 quote_chain 优先级依次尝试全市场/样本快照，保持统一数据源路由。"""
        errors: list[str] = []
        for child in self._ordered(self.quote_chain):
            try:
                frame, source = await child.spot_frame(symbols)
            except MarketDataMiss as exc:
                errors.append(f"{child.name}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                health.record(self._health_key(child), False, str(exc))
                errors.append(f"{child.name}: {exc}")
                continue
            if frame is not None and not frame.empty:
                health.record(self._health_key(child), True)
                return frame, source
            errors.append(f"{child.name}: 空快照")
        if symbols is not None:
            return await super().spot_frame(symbols)
        raise MarketDataError(
            f"{self.market.value} 市场快照取数失败：{' | '.join(errors[-3:])}"
        )
