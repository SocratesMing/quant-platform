"""OANDA v20 数据源（外汇 / 贵金属现货）。

纯 HTTP（httpx）实现，不需要额外依赖，只需要 `QUANT_OANDA_TOKEN`
（以及查报价时需要的 `QUANT_OANDA_ACCOUNT_ID`）。默认走 practice 环境。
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

KEY = "oanda"

GRANULARITY: dict[Period, str] = {
    Period.M1: "M1",
    Period.M5: "M5",
    Period.M15: "M15",
    Period.M30: "M30",
    Period.H1: "H1",
    Period.D1: "D",
    Period.W1: "W",
    Period.MON1: "M",
}


def availability() -> tuple[bool, str]:
    if not settings.oanda_token:
        return False, "未配置 QUANT_OANDA_TOKEN"
    return True, f"已启用（{settings.oanda_env}）"


def build(market: MarketKey, info: MarketInfo) -> MarketAdapter | None:
    available, _ = availability()
    return OandaAdapter(market, info) if available else None


def _base_url() -> str:
    return (
        "https://api-fxtrade.oanda.com"
        if settings.oanda_env == "live"
        else "https://api-fxpractice.oanda.com"
    )


def to_instrument(symbol: str) -> str:
    """EURUSD -> EUR_USD ；XAUUSD -> XAU_USD ；已是下划线格式则原样返回。"""
    text = symbol.strip().upper()
    if "_" in text:
        return text
    compact = text.replace("/", "")
    return f"{compact[:3]}_{compact[3:]}" if len(compact) == 6 else compact


class OandaAdapter(MarketAdapter):
    """OANDA 的优点是外汇/贵金属 7x24 且带真实点差，适合做分钟级研究。"""

    name = KEY

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

    # ------------------------------------------------------------------ HTTP
    @staticmethod
    def _headers() -> dict[str, str]:
        return {"Authorization": f"Bearer {settings.oanda_token}", "Accept-Datetime-Format": "RFC3339"}

    async def _get(self, path: str, params: dict[str, object]) -> dict:
        url = f"{_base_url()}{path}"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(url, params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            raise MarketDataError(f"OANDA 网络错误：{exc}") from exc
        if response.status_code >= 400:
            raise MarketDataError(f"OANDA {response.status_code}：{response.text[:200]}")
        return response.json()

    # ------------------------------------------------------------------ 搜索
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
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
        granularity = GRANULARITY.get(period)
        if granularity is None:
            raise MarketDataMiss(f"OANDA 不支持周期 {period.value}")
        instrument = to_instrument(symbol)
        params: dict[str, object] = {"granularity": granularity, "price": "M"}
        if start or end:
            params["from"] = _rfc3339(start) if start else _rfc3339(
                (datetime.now() - timedelta(days=365)).isoformat()
            )
            params["to"] = _rfc3339(end) if end else datetime.now().isoformat(timespec="seconds")
        else:
            params["count"] = max(2, min(limit, 5000))

        payload = await self._get(f"/v3/instruments/{instrument}/candles", params)
        candles = payload.get("candles", [])
        bars: list[KlineBar] = []
        for item in candles:
            mid = item.get("mid") or item.get("bid") or item.get("ask") or {}
            close = to_float(mid.get("c"))
            if close <= 0:
                continue
            bars.append(
                KlineBar(
                    time=str(item.get("time", ""))[:16],
                    open=to_float(mid.get("o"), close),
                    high=to_float(mid.get("h"), close),
                    low=to_float(mid.get("l"), close),
                    close=close,
                    volume=to_float(item.get("volume")),
                    amount=0.0,
                    open_interest=0.0,
                )
            )
        if not bars:
            raise MarketDataMiss(f"OANDA 返回空数据（{instrument} {period.value}）")
        bars.sort(key=lambda bar: bar.time)
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source=f"{KEY}:candles",
            bars=bars[-limit:],
        )

    # ------------------------------------------------------------------ 快照
    async def quote(self, symbol: str) -> QuoteSnapshot:
        instrument = to_instrument(symbol)
        if settings.oanda_account_id:
            payload = await self._get(
                f"/v3/accounts/{settings.oanda_account_id}/pricing",
                {"instruments": instrument},
            )
            prices = payload.get("prices", [])
            if prices:
                price = prices[0]
                bid = to_float((price.get("bids") or [{}])[0].get("price"))
                ask = to_float((price.get("asks") or [{}])[0].get("price"))
                mid = (bid + ask) / 2 if bid and ask else to_float(price.get("closeoutBid"))
                if mid > 0:
                    known = find_symbol(self.market, symbol)
                    return QuoteSnapshot(
                        market=self.market,
                        symbol=symbol,
                        name=known.name if known else symbol,
                        price=round(mid, 8),
                        prev_close=round(mid, 8),
                        open=round(mid, 8),
                        high=round(mid, 8),
                        low=round(mid, 8),
                        bid=round(bid, 8),
                        ask=round(ask, 8),
                        currency="USD",
                        timestamp=str(price.get("time", ""))[:19],
                        data_as_of=str(price.get("time", ""))[:19],
                        source=f"{KEY}:pricing",
                    )
        # 没有账户 ID 时用最近一根分钟线的收盘价兜底
        response = await self.kline(symbol, Period.M1, limit=2)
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
            change=round(change, 8),
            change_pct=round(change / prev.close * 100, 4) if prev.close else 0.0,
            currency="USD",
            timestamp=last.time,
            data_as_of=last.time,
            source=f"{KEY}:candles:M1",
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        raise MarketDataMiss("OANDA 未提供五档盘口接口")


def _rfc3339(value: str) -> str:
    text = value.strip().replace(" ", "T")
    if len(text) == 10:
        return f"{text}T00:00:00Z"
    return text if text.endswith("Z") else f"{text}Z"
