"""实时行情连通性自检：逐个市场调用 akshare，打印耗时与取到的数据。

用法（backend 目录下）：
    $env:QUANT_DATA_MODE = "live"     # 或 auto（失败自动降级）
    uv run python scripts/check_live_markets.py
"""

from __future__ import annotations

import asyncio
import time

from app.core.config import settings
from app.schemas.market import MarketKey, Period
from app.services.market.registry import available_adapters, get_adapter, reset_adapters

MARKETS = ["a_share", "futures", "metals", "forex", "us_stock", "hk_stock"]


async def check(market_key: str) -> dict[str, object]:
    market = MarketKey(market_key)
    adapter = get_adapter(market)
    symbol = adapter.info.default_symbols[0] if adapter.info.default_symbols else ""
    result: dict[str, object] = {"market": market_key, "symbol": symbol, "adapter": adapter.name}

    started = time.perf_counter()
    try:
        response = await adapter.kline(symbol, Period.D1, limit=5)
        bars = response.bars
        result["kline"] = f"OK {len(bars)} 根，最后 {bars[-1].time} close={bars[-1].close}" if bars else "空"
    except Exception as exc:  # noqa: BLE001
        result["kline"] = f"FAIL {type(exc).__name__}: {exc}"
    result["kline_ms"] = round((time.perf_counter() - started) * 1000)

    started = time.perf_counter()
    try:
        quote = await adapter.quote(symbol)
        result["quote"] = f"OK {quote.name} price={quote.price} chg={quote.change_pct}%"
    except Exception as exc:  # noqa: BLE001
        result["quote"] = f"FAIL {type(exc).__name__}: {exc}"
    result["quote_ms"] = round((time.perf_counter() - started) * 1000)

    started = time.perf_counter()
    try:
        book = await adapter.orderbook(symbol, depth=5)
        result["orderbook"] = f"OK {len(book.bids)}x{len(book.asks)} 价差={book.spread} 源={book.source}"
    except Exception as exc:  # noqa: BLE001
        result["orderbook"] = f"FAIL {type(exc).__name__}: {exc}"
    result["orderbook_ms"] = round((time.perf_counter() - started) * 1000)

    return result


async def main() -> None:
    reset_adapters()
    print(f"data_mode = {settings.data_mode}")
    print(f"adapters  = {available_adapters()}")
    for key in MARKETS:
        result = await check(key)
        print(f"\n[{result['market']}] {result['symbol']}  adapter={result['adapter']}")
        print(f"  kline     ({result['kline_ms']:>6}ms): {result['kline']}")
        print(f"  quote     ({result['quote_ms']:>6}ms): {result['quote']}")
        print(f"  orderbook ({result['orderbook_ms']:>6}ms): {result['orderbook']}")

    await check_extras()


async def check_extras() -> None:
    """易出问题的边角：周期重采样、伦敦金银、跨品种搜索。"""
    print("\n--- 扩展检查 ---")
    metals = get_adapter(MarketKey.METALS)
    for symbol in ("Au99.99", "XAUUSD", "XAGUSD"):
        await probe(f"[metals] {symbol}", lambda s=symbol: metals.kline(s, Period.D1, limit=5))

    a_share = get_adapter(MarketKey.A_SHARE)
    for period in (Period.D1, Period.W1, Period.MON1):
        await probe(
            f"[a_share] 600519 {period.value}",
            lambda p=period: a_share.kline("600519", p, limit=40),
        )
    for period in (Period.M1, Period.M5, Period.H1):
        await probe(
            f"[a_share] 600519 {period.value}",
            lambda p=period: a_share.kline("600519", p, limit=30),
        )

    futures = get_adapter(MarketKey.FUTURES)
    for period in (Period.M5, Period.H1):
        await probe(
            f"[futures] RB0 {period.value}",
            lambda p=period: futures.kline("RB0", p, limit=30),
        )

    forex = get_adapter(MarketKey.FOREX)
    for symbol in ("USDCNH", "USDJPY", "AUDUSD"):
        await probe(f"[forex] {symbol}", lambda s=symbol: forex.kline(s, Period.D1, limit=5))

    for keyword in ("茅台", "600519"):
        try:
            results = await a_share.search(keyword, 3)
            names = ", ".join(f"{item.symbol} {item.name}" for item in results)
            print(f"[search] {keyword}: {names or '无结果'}")
        except Exception as exc:  # noqa: BLE001
            print(f"[search] {keyword}: FAIL {type(exc).__name__}: {exc}")


async def probe(label: str, factory) -> None:  # type: ignore[no-untyped-def]
    started = time.perf_counter()
    try:
        response = await factory()
        bars = response.bars
        span = f"{bars[0].time}..{bars[-1].time}" if bars else "-"
        close = bars[-1].close if bars else 0
        print(f"{label}: OK {len(bars)} 根 {span} close={close} src={response.source}")
    except Exception as exc:  # noqa: BLE001
        print(f"{label}: FAIL {type(exc).__name__}: {exc}")
    finally:
        print(f"    耗时 {round((time.perf_counter() - started) * 1000)}ms")


if __name__ == "__main__":
    asyncio.run(main())
