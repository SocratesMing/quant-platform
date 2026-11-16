"""本地行情库适配器：把 data/store 里的 Parquet 当作一个数据源。"""

from __future__ import annotations

from datetime import datetime

from app.schemas.market import (
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.base import MarketAdapter, MarketDataMiss, synthetic_ladder
from app.services.market.catalog import MARKET_INFO, find_symbol, search_catalog
from app.services.market.store import LocalDataStore, SeriesInfo


class LocalStoreAdapter(MarketAdapter):
    """优先级最高的读取源：命中且新鲜就完全不打扰上游。"""

    name = "local"

    def __init__(
        self,
        market: MarketKey,
        info: MarketInfo,
        store: LocalDataStore,
        *,
        require_fresh: bool = True,
        allow_simulated_source: bool = True,
    ) -> None:
        super().__init__(market, info)
        self.store = store
        self.require_fresh = require_fresh
        self.allow_simulated_source = allow_simulated_source

    # ------------------------------------------------------------------ 搜索
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        text = keyword.strip().upper()
        results: list[SymbolInfo] = []
        seen: set[str] = set()
        for item in self.store.info():
            if item.market != self.market.value:
                continue
            if text and text not in item.symbol.upper():
                continue
            if item.symbol in seen:
                continue
            known = find_symbol(self.market, item.symbol)
            results.append(
                SymbolInfo(
                    symbol=item.symbol,
                    name=known.name if known else item.symbol,
                    market=self.market,
                    exchange=known.exchange if known else "",
                    currency=info_currency(self.market),
                    industry=(known.industry if known else "") + " · 本地库",
                    extra={
                        "rows": item.rows,
                        "end": item.end,
                        "period": item.period,
                        "adjust": item.adjust,
                    },
                )
            )
            seen.add(item.symbol)
            if len(results) >= limit:
                break
        if results:
            return results
        return search_catalog(self.market, keyword, limit)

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
        if self.require_fresh and not self.store.is_fresh(self.market, symbol, period, adjust):
            item = self.store.series(self.market, symbol, period, adjust)
            reason = f"本地数据过期（最后 {item.end}）" if item else "本地无数据"
            raise MarketDataMiss(reason)
        item = self.store.series(self.market, symbol, period, adjust)
        if (
            item is not None
            and not self.allow_simulated_source
            and is_simulated_source(item.source)
        ):
            raise MarketDataMiss(f"本地数据来源为模拟行情（{item.source}）")
        bars = self.store.read(
            self.market,
            symbol,
            period,
            adjust,
            start=start,
            end=end,
            limit=limit,
        )
        if not bars:
            raise MarketDataMiss("本地无数据")
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source="local:parquet",
            revision=item.revision if item else 0,
            bars=bars,
        )

    # ------------------------------------------------------------------ 快照
    async def quote(self, symbol: str) -> QuoteSnapshot:
        # 股票类优先使用前复权日线，保证除权除息后的昨收口径一致；其余市场
        # 通常只有不复权数据。unknown 是旧库迁移标记，绝不能冒充成某个口径。
        candidates = (
            ("qfq", "none")
            if self.market in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)
            else ("none",)
        )
        chosen: tuple[str, SeriesInfo] | None = None
        simulated_sources: list[str] = []
        for adjust in candidates:
            item = self.store.series(self.market, symbol, Period.D1, adjust)
            if item is None:
                continue
            if not self.allow_simulated_source and is_simulated_source(item.source):
                simulated_sources.append(item.source)
                continue
            chosen = (adjust, item)
            break
        if chosen is None:
            if simulated_sources:
                raise MarketDataMiss(f"本地数据来源为模拟行情（{simulated_sources[0]}）")
            raise MarketDataMiss("本地无可用快照数据")
        adjust = chosen[0]
        bars = self.store.read(self.market, symbol, Period.D1, adjust, limit=2)
        if not bars:
            raise MarketDataMiss("本地无数据")
        last = bars[-1]
        prev = bars[-2] if len(bars) > 1 else last
        change = last.close - prev.close
        fresh = self.store.is_fresh(self.market, symbol, Period.D1, adjust)
        known = find_symbol(self.market, symbol)
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            price=last.close,
            prev_close=prev.close,
            open=last.open,
            high=last.high,
            low=last.low,
            change=round(change, 6),
            change_pct=round(change / prev.close * 100, 4) if prev.close else 0.0,
            volume=last.volume,
            amount=last.amount,
            bid=last.close,
            ask=last.close,
            currency=info_currency(self.market),
            status="close" if fresh else "stale",
            timestamp=last.time,
            data_as_of=last.time,
            source="local:parquet",
            extra={"as_of": last.time, "storage": "local", "adjust": adjust},
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        quote = await self.quote(symbol)
        bids, asks, _ = synthetic_ladder(self.market, symbol, quote.price, depth)
        return OrderBookResponse(
            market=self.market,
            symbol=symbol,
            bids=bids,
            asks=asks,
            bids_volume=sum(item.volume for item in bids),
            asks_volume=sum(item.volume for item in asks),
            spread=round(asks[0].price - bids[0].price, 8) if bids and asks else 0.0,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            data_as_of=quote.data_as_of,
            source="local:derived",
        )


def info_currency(market: MarketKey) -> str:
    return MARKET_INFO[market].currency


def is_simulated_source(source: str | None) -> bool:
    """统一识别所有模拟 / 降级来源，防止它们进入正式回测。"""
    text = str(source or "").strip().lower()
    return text == "sim" or text.startswith("sim(") or "模拟" in text or text.startswith("synthetic")
