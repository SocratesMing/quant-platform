"""确定性合成行情适配器。

用途：
1. 离线演示 / 单元测试（QUANT_DATA_MODE=sim）；
2. 真实数据源不可用时的降级兜底（QUANT_DATA_MODE=auto）。

同一 market+symbol+period 永远生成同一条路径，保证回测可复现。
"""

from __future__ import annotations

import contextlib
import hashlib
from datetime import datetime, timedelta

import numpy as np

from app.schemas.market import (
    KlineBar,
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookLevel,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.base import MarketAdapter
from app.services.market.catalog import SYMBOL_CATALOG, find_symbol, search_catalog

# 各市场的基准价、年化波动率、年化漂移、tick
MARKET_PROFILE: dict[MarketKey, tuple[float, float, float, float]] = {
    MarketKey.A_SHARE: (38.0, 0.32, 0.06, 0.01),
    MarketKey.FUTURES: (3800.0, 0.22, 0.03, 1.0),
    MarketKey.METALS: (620.0, 0.16, 0.05, 0.01),
    MarketKey.FOREX: (1.0850, 0.08, 0.005, 0.0001),
    MarketKey.US_STOCK: (185.0, 0.38, 0.12, 0.01),
    MarketKey.HK_STOCK: (108.0, 0.34, 0.04, 0.01),
}

PERIOD_MINUTES: dict[Period, int] = {
    Period.M1: 1,
    Period.M5: 5,
    Period.M15: 15,
    Period.M30: 30,
    Period.H1: 60,
    Period.D1: 60 * 24,
    Period.W1: 60 * 24 * 7,
    Period.MON1: 60 * 24 * 30,
}


def _seed(*parts: object) -> int:
    digest = hashlib.md5("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def _base_price(market: MarketKey, symbol: str) -> float:
    known = find_symbol(market, symbol)
    if known and known.extra.get("base_price"):
        return float(known.extra["base_price"])
    default, _, _, _ = MARKET_PROFILE[market]
    jitter = (_seed(market.value, symbol.upper()) % 1000) / 1000.0
    return round(default * (0.55 + jitter * 1.1), 4)


def price_path(market: MarketKey, symbol: str, period: Period, count: int) -> np.ndarray:
    """生成确定性几何布朗运动价格序列。

    波动率按周期折算（日线 = 1/365 年），再叠加 2~4 个完整周期的温和波动项。
    周期项只改变形态、不累积漂移，保证长序列的量级与真实市场一致。
    """
    _, annual_vol, annual_drift, _ = MARKET_PROFILE[market]
    minutes = PERIOD_MINUTES[period]
    steps_per_year = (365 * 24 * 60) / minutes

    rng = np.random.default_rng(_seed(market.value, symbol.upper(), period.value))
    dt = 1.0 / steps_per_year
    mu = (annual_drift - 0.5 * annual_vol**2) * dt
    sigma = annual_vol * np.sqrt(dt)
    shocks = rng.normal(mu, sigma, count)
    log_path = np.cumsum(shocks)

    cycles = 2 + _seed("cycles", market.value, symbol.upper(), period.value) % 3
    phase = np.linspace(0.0, 2.0 * np.pi * cycles, count, endpoint=True)
    amplitude = sigma * np.sqrt(count) * 0.6
    prices = _base_price(market, symbol) * np.exp(log_path + np.sin(phase) * amplitude)
    return np.round(prices, _decimals(market))


def _decimals(market: MarketKey) -> int:
    return 5 if market is MarketKey.FOREX else 2


def _tick(market: MarketKey) -> float:
    return MARKET_PROFILE[market][3]


def _timestamps(period: Period, count: int, end: datetime | None = None) -> list[datetime]:
    end = end or datetime.now()
    minutes = PERIOD_MINUTES[period]
    if period in (Period.D1, Period.W1, Period.MON1):
        step = {Period.D1: 1, Period.W1: 7, Period.MON1: 30}[period]
        stamps: list[datetime] = []
        cursor = end.replace(hour=15, minute=0, second=0, microsecond=0)
        while len(stamps) < count:
            stamps.append(cursor)
            cursor -= timedelta(days=step)
            while cursor.weekday() >= 5:  # 跳过周末
                cursor -= timedelta(days=1)
        return list(reversed(stamps))
    cursor = end.replace(second=0, microsecond=0)
    stamps = [cursor - timedelta(minutes=minutes * i) for i in range(count)]
    return list(reversed(stamps))


class SimulatedAdapter(MarketAdapter):
    """基于确定性随机过程的合成行情，永不失败。"""

    name = "sim"

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        results = search_catalog(self.market, keyword, limit)
        if results:
            return results
        # 目录未命中时，允许直接以用户输入的代码作为品种
        cleaned = keyword.strip().upper()
        if not cleaned:
            return []
        return [SymbolInfo(symbol=cleaned, name=cleaned, market=self.market, currency=self.info.currency)]

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        limit = max(2, min(limit, 20_000))
        stamps = _timestamps(period, limit)
        if start:
            with contextlib.suppress(ValueError):
                stamps = [item for item in stamps if item >= datetime.fromisoformat(start)]
        if end:
            try:
                end_dt = datetime.fromisoformat(end)
                stamps = [item for item in stamps if item <= end_dt]
            except ValueError:
                pass

        count = len(stamps)
        closes = price_path(self.market, symbol, period, count)
        rng = np.random.default_rng(_seed("ohlc", self.market.value, symbol.upper(), period.value))
        spread = np.abs(rng.normal(0, 0.004, count)) * closes
        opens = np.concatenate([[closes[0] * (1 - rng.normal(0, 0.002))], closes[:-1]])
        highs = np.maximum(opens, closes) + spread
        lows = np.minimum(opens, closes) - spread
        volume_scale = (
            1_000_000 if self.market in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK) else 50_000
        )
        volumes = np.abs(rng.normal(1.0, 0.35, count)) * volume_scale

        bars = [
            KlineBar(
                time=stamps[i].isoformat(timespec="minutes"),
                open=round(float(opens[i]), _decimals(self.market)),
                high=round(float(highs[i]), _decimals(self.market)),
                low=round(float(lows[i]), _decimals(self.market)),
                close=round(float(closes[i]), _decimals(self.market)),
                volume=round(float(volumes[i]), 2),
                amount=round(float(volumes[i] * closes[i]), 2),
                open_interest=round(float(volumes[i] * 0.35), 2)
                if self.market is MarketKey.FUTURES
                else 0.0,
            )
            for i in range(count)
        ]
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source=self.name,
            bars=bars,
        )

    async def quote(self, symbol: str) -> QuoteSnapshot:
        bars = (await self.kline(symbol, Period.D1, limit=3)).bars
        last, prev = bars[-1], bars[-2] if len(bars) > 1 else bars[-1]
        change = last.close - prev.close
        known = find_symbol(self.market, symbol)
        ticks = _tick(self.market)
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            price=last.close,
            prev_close=prev.close,
            open=last.open,
            high=last.high,
            low=last.low,
            change=round(change, _decimals(self.market)),
            change_pct=round(change / prev.close * 100, 4) if prev.close else 0.0,
            volume=last.volume,
            amount=last.amount,
            bid=round(last.close - ticks, _decimals(self.market)),
            ask=round(last.close + ticks, _decimals(self.market)),
            amplitude=round((last.high - last.low) / prev.close * 100, 4) if prev.close else 0.0,
            turnover_rate=round(float(_seed("turnover", symbol) % 500) / 100, 2),
            currency=self.info.currency,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            data_as_of=datetime.now().isoformat(timespec="seconds"),
            source=self.name,
            extra={"note": "合成行情，仅用于演示与回测"},
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        snapshot = await self.quote(symbol)
        tick = _tick(self.market)
        rng = np.random.default_rng(
            _seed("book", self.market.value, symbol.upper(), int(datetime.now().timestamp() // 2))
        )
        bids = [
            OrderBookLevel(
                level=i + 1,
                price=round(snapshot.bid - tick * i, _decimals(self.market)),
                volume=round(float(abs(rng.normal(1, 0.4)) * 1200), 0),
            )
            for i in range(depth)
        ]
        asks = [
            OrderBookLevel(
                level=i + 1,
                price=round(snapshot.ask + tick * i, _decimals(self.market)),
                volume=round(float(abs(rng.normal(1, 0.4)) * 1200), 0),
            )
            for i in range(depth)
        ]
        bid_volume = sum(item.volume for item in bids)
        ask_volume = sum(item.volume for item in asks)
        return OrderBookResponse(
            market=self.market,
            symbol=symbol,
            bids=bids,
            asks=asks,
            bids_volume=bid_volume,
            asks_volume=ask_volume,
            spread=round(asks[0].price - bids[0].price, _decimals(self.market)) if asks and bids else 0.0,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            data_as_of=snapshot.data_as_of,
            source=self.name,
        )


def catalog_symbols(market: MarketKey) -> list[SymbolInfo]:
    return SYMBOL_CATALOG.get(market, [])
