"""Polygon.io 数据源（美股）。

需要 `QUANT_POLYGON_API_KEY`。免费档只提供 EOD 聚合数据且有频率限制，
分钟级与快照接口通常需要付费档；拿不到时链路会自动继续降级。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx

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
from app.services.market.base import MarketAdapter, MarketDataError, MarketDataMiss, to_float
from app.services.market.catalog import find_symbol, search_catalog

KEY = "polygon"
BASE_URL = "https://api.polygon.io"

# period -> (multiplier, timespan)
AGG: dict[Period, tuple[int, str]] = {
    Period.M1: (1, "minute"),
    Period.M5: (5, "minute"),
    Period.M15: (15, "minute"),
    Period.M30: (30, "minute"),
    Period.H1: (1, "hour"),
    Period.D1: (1, "day"),
    Period.W1: (1, "week"),
    Period.MON1: (1, "month"),
}


def availability() -> tuple[bool, str]:
    if not settings.polygon_api_key:
        return False, "未配置 QUANT_POLYGON_API_KEY"
    return True, "已启用"


def build(market: MarketKey, info: MarketInfo) -> MarketAdapter | None:
    available, _ = availability()
    return PolygonAdapter(market, info) if available else None


class PolygonAdapter(MarketAdapter):
    name = KEY

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

    async def _get(self, path: str, params: dict[str, object] | None = None) -> dict:
        query: dict[str, object] = {"apiKey": settings.polygon_api_key, **(params or {})}
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(f"{BASE_URL}{path}", params=query)
        except httpx.HTTPError as exc:
            raise MarketDataError(f"Polygon 网络错误：{exc}") from exc
        if response.status_code >= 400:
            raise MarketDataError(f"Polygon {response.status_code}：{response.text[:200]}")
        return response.json()

    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        if not keyword.strip():
            return search_catalog(self.market, keyword, limit)
        try:
            payload = await self._get(
                "/v3/reference/tickers",
                {"search": keyword.strip(), "market": "stocks", "active": "true", "limit": min(limit, 50)},
            )
        except Exception as exc:  # noqa: BLE001
            self.log_fallback("search", keyword, exc)
            return search_catalog(self.market, keyword, limit)
        results = [
            SymbolInfo(
                symbol=str(item.get("ticker", "")),
                name=str(item.get("name", "")),
                market=self.market,
                exchange=str(item.get("primary_exchange", "")),
                currency="USD",
                industry=str(item.get("sic_description", "")),
                extra={"source": KEY},
            )
            for item in payload.get("results", [])[:limit]
        ]
        return results or search_catalog(self.market, keyword, limit)

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        spec = AGG.get(period)
        if spec is None:
            raise MarketDataMiss(f"Polygon 不支持周期 {period.value}")
        multiplier, timespan = spec
        now = datetime.now()
        span_days = max(30, int(limit * (1.6 if period in (Period.D1, Period.W1, Period.MON1) else 0.2)) + 10)
        start_date = (start or (now - timedelta(days=span_days)).strftime("%Y-%m-%d"))
        end_date = (end or now.strftime("%Y-%m-%d"))
        ticker = symbol.strip().upper()
        payload = await self._get(
            f"/v2/aggs/ticker/{ticker}/range/{multiplier}/{timespan}/{start_date}/{end_date}",
            {"adjusted": "true", "sort": "asc", "limit": 50000},
        )
        bars: list[KlineBar] = []
        for item in payload.get("results", []) or []:
            close = to_float(item.get("c"))
            if close <= 0:
                continue
            stamp = datetime.fromtimestamp(to_float(item.get("t")) / 1000)
            bars.append(
                KlineBar(
                    time=stamp.isoformat(timespec="minutes"),
                    open=to_float(item.get("o"), close),
                    high=to_float(item.get("h"), close),
                    low=to_float(item.get("l"), close),
                    close=close,
                    volume=to_float(item.get("v")),
                    amount=to_float(item.get("vw")) * to_float(item.get("v")),
                    open_interest=0.0,
                )
            )
        if not bars:
            raise MarketDataMiss(f"Polygon 返回空数据（{ticker} {period.value}）")
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source=f"{KEY}:aggs",
            bars=bars[-limit:],
        )

    async def quote(self, symbol: str) -> QuoteSnapshot:
        ticker = symbol.strip().upper()
        try:
            payload = await self._get(f"/v3/snapshot/locale/us/markets/stocks/tickers/{ticker}")
            snapshot = payload.get("ticker", {})
            day = snapshot.get("day", {})
            prev = snapshot.get("prevDay", {})
            price = to_float((snapshot.get("lastTrade") or {}).get("p")) or to_float(day.get("c"))
            prev_close = to_float(prev.get("c")) or price
            if price > 0:
                change = price - prev_close
                known = find_symbol(self.market, symbol)
                return QuoteSnapshot(
                    market=self.market,
                    symbol=symbol,
                    name=known.name if known else symbol,
                    price=price,
                    prev_close=prev_close,
                    open=to_float(day.get("o"), price),
                    high=to_float(day.get("h"), price),
                    low=to_float(day.get("l"), price),
                    change=round(change, 6),
                    change_pct=round(change / prev_close * 100, 4) if prev_close else 0.0,
                    volume=to_float(day.get("v")),
                    amount=to_float(day.get("v")) * to_float(day.get("vw")),
                    currency="USD",
                    timestamp=datetime.now().isoformat(timespec="seconds"),
                    source=f"{KEY}:snapshot",
                )
        except Exception as exc:  # noqa: BLE001
            self.log_fallback("quote", symbol, exc)

        response = await self.kline(symbol, Period.D1, limit=2)
        last, prev = response.bars[-1], response.bars[-2] if len(response.bars) > 1 else response.bars[-1]
        change = last.close - prev.close
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            name=response.name,
            price=last.close,
            prev_close=prev.close,
            open=last.open,
            high=last.high,
            low=last.low,
            change=round(change, 6),
            change_pct=round(change / prev.close * 100, 4) if prev.close else 0.0,
            volume=last.volume,
            amount=last.amount,
            currency="USD",
            timestamp=last.time,
            data_as_of=last.time,
            source=f"{KEY}:aggs:D1",
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        raise MarketDataMiss("Polygon 免费/标准档不提供 L2 盘口")
