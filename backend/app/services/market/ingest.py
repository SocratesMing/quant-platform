"""历史数据入库：从真实链路抓取 K 线并写入本地行情库。"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from app.core.logging import logger
from app.schemas.market import MarketKey, Period
from app.services.market.base import MarketAdapter
from app.services.market.catalog import MARKET_INFO
from app.services.market.local_source import is_simulated_source
from app.services.market.service import market_service
from app.services.market.store import SeriesInfo, default_adjust, get_store, normalize_adjust

EARLIEST_HISTORY_START = "1990-01-01"
MAX_HISTORY_BARS = 20_000
DAILY_HISTORY_PERIODS = {Period.D1, Period.W1, Period.MON1}


def resolve_history_start(start: str | None, period: Period | str) -> str | None:
    """Resolve the configured start; empty daily history starts at listing date."""
    value = str(start or "").strip()
    if value:
        return value
    return EARLIEST_HISTORY_START if Period(period) in DAILY_HISTORY_PERIODS else None


@dataclass(slots=True)
class IngestResult:
    market: str
    symbol: str
    period: str
    adjust: str
    ok: bool
    rows: int = 0
    start: str = ""
    end: str = ""
    source: str = ""
    revision: int = 0
    changed: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


async def ingest_series(
    market: MarketKey | str,
    symbol: str,
    period: Period | str = Period.D1,
    *,
    bars: int = 2000,
    start: str | None = None,
    end: str | None = None,
    adjust: str = "qfq",
    adapter: MarketAdapter | None = None,
    allow_simulated: bool = False,
    incremental: bool = False,
    overlap_days: int = 3,
    full_refresh_days: int = 0,
) -> IngestResult:
    """抓取一段历史并写入本地库（自动与已有数据合并去重）。"""
    key = MarketKey(market)
    period_key = Period(period)
    adjust_key = normalize_adjust(adjust)
    result = IngestResult(
        market=key.value,
        symbol=symbol,
        period=period_key.value,
        adjust=adjust_key,
        ok=False,
    )
    try:
        existing = get_store().series(key, symbol, period_key, adjust_key)
        request_bars = bars
        request_start = start
        effective_incremental = incremental
        if (
            effective_incremental
            and full_refresh_days > 0
            and adjust_key in {"qfq", "hfq"}
            and existing is not None
        ):
            try:
                last_full = datetime.fromisoformat(existing.full_refreshed_at)
            except ValueError:
                last_full = None
            if last_full is None or (datetime.now() - last_full).days >= full_refresh_days:
                effective_incremental = False

        if effective_incremental and existing is not None:
            try:
                last_data = datetime.fromisoformat(existing.end)
            except ValueError:
                last_data = None
            if last_data is not None:
                # 多回看几天覆盖上一根 K 线修订、周末和短假期；通常只会真正
                # 新增零到两根。若本地已落后很久，则按缺口放大本次请求数量。
                overlap = max(0, overlap_days)
                request_start = (last_data - timedelta(days=overlap)).date().isoformat()
                missing_days = max(0, (datetime.now() - last_data).days)
                request_bars = min(bars, max(60, missing_days + overlap + 10))
        elif request_start:
            # Full downloads use a source-independent ceiling high enough for
            # daily history back to the 1990s; adapters still return only what exists.
            request_bars = max(request_bars, MAX_HISTORY_BARS)

        if adapter is not None:
            response = await adapter.kline(
                symbol,
                period_key,
                request_bars,
                request_start,
                end,
                adjust_key,
            )
        else:
            response = await market_service.remote_kline(
                key,
                symbol,
                period_key,
                limit=request_bars,
                start=request_start,
                end=end,
                adjust=adjust_key,
            )
        if not response.bars:
            result.error = "上游返回空数据"
            return result
        if not allow_simulated and is_simulated_source(response.source):
            result.error = f"拒绝把模拟行情写入正式本地库：{response.source}"
            return result
        info: SeriesInfo = await asyncio.to_thread(
            get_store().write,
            key,
            symbol,
            period_key,
            response.bars,
            response.source,
            adjust_key,
            full_refresh=not effective_incremental,
        )
        result.ok = True
        result.rows = info.rows
        result.start = info.start
        result.end = info.end
        result.source = info.source
        result.revision = info.revision
        result.changed = existing is None or info.revision != existing.revision
        logger.info(
            "入库 {} {} {}：{} 根（{}{}）← {}",
            key.value,
            symbol,
            period_key.value,
            info.rows,
            info.start,
            f" → {info.end}",
            info.source,
        )
    except Exception as exc:  # noqa: BLE001
        result.error = f"{type(exc).__name__}: {exc}"
        logger.warning("入库失败 {} {} {}：{}", key.value, symbol, period_key.value, exc)
    return result


async def ingest_many(
    market: MarketKey | str,
    symbols: list[str],
    period: Period | str = Period.D1,
    *,
    bars: int = 2000,
    start: str | None = None,
    end: str | None = None,
    adjust: str = "qfq",
    concurrency: int = 4,
    incremental: bool = False,
    full_refresh_days: int = 0,
) -> list[IngestResult]:
    """并发入库一组品种（默认 4 并发，统一经由 market_service 路由取数）。"""
    key = MarketKey(market)
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def one(symbol: str) -> IngestResult:
        async with semaphore:
            return await ingest_series(
                key,
                symbol,
                period,
                bars=bars,
                start=start,
                end=end,
                adjust=adjust,
                incremental=incremental,
                full_refresh_days=full_refresh_days,
            )

    return list(await asyncio.gather(*(one(symbol) for symbol in symbols)))


async def ingest_default_universe(
    period: Period | str = Period.D1,
    *,
    bars: int = 2000,
    start: str | None = None,
    end: str | None = None,
    markets: list[MarketKey] | None = None,
    adjust: str | None = None,
    concurrency: int = 4,
) -> list[IngestResult]:
    """把各市场的默认品种全部入库（一键初始化本地库）。"""
    targets = markets or list(MARKET_INFO.keys())
    results: list[IngestResult] = []
    for market in targets:
        symbols = MARKET_INFO[market].default_symbols
        market_adjust = adjust or default_adjust(market)
        results.extend(
            await ingest_many(
                market,
                symbols,
                period,
                bars=bars,
                start=start,
                end=end,
                adjust=market_adjust,
                concurrency=concurrency,
            )
        )
    return results
