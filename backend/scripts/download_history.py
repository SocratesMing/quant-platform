"""下载历史行情并写入本地库。

用法（backend 目录下）：
    uv run python scripts/download_history.py                      # 六大市场默认品种，从上市以来下载
    uv run python scripts/download_history.py --market a_share --symbols 600519,000001
    uv run python scripts/download_history.py --market a_share --start 2018-01-01
    uv run python scripts/download_history.py --market forex --period 60m --bars 5000
    uv run python scripts/download_history.py --all-markets --period 1d
"""

from __future__ import annotations

import argparse
import asyncio
import re
import time

from app.core.config import settings
from app.schemas.market import MarketKey, Period
from app.services.market.catalog import MARKET_INFO
from app.services.market.ingest import (
    IngestResult,
    ingest_default_universe,
    ingest_many,
    resolve_history_start,
)
from app.services.market.store import get_store


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="下载历史行情到本地库")
    parser.add_argument("--market", choices=[item.value for item in MarketKey], help="只下载某个市场")
    parser.add_argument("--symbols", default="", help="逗号分隔的品种代码，缺省用市场默认品种")
    parser.add_argument("--period", default=Period.D1.value, choices=[item.value for item in Period])
    parser.add_argument("--bars", type=int, default=2000, help="每品种抓取的 K 线根数")
    parser.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--adjust", default="qfq", choices=["none", "qfq", "hfq"])
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--all-markets", action="store_true", help="忽略 --market，下载全部市场默认品种")
    parser.add_argument("--verify", action="store_true", help="入库后再取一次行情，确认已命中本地库")
    # PowerShell 会把 600519,000001 当成数组拆开，这里顺带接住多余的位置参数
    parser.add_argument("extra", nargs="*", help=argparse.SUPPRESS)
    return parser.parse_args()


def parse_symbols(args: argparse.Namespace) -> list[str]:
    raw = " ".join([args.symbols, *getattr(args, "extra", [])])
    symbols: list[str] = []
    for item in re.split(r"[,\s]+", raw):
        if not item:
            continue
        # PowerShell 会把 000001 当数字处理成 1，这里补回 6 位股票代码
        symbols.append(item.zfill(6) if item.isdigit() and len(item) < 6 else item)
    return symbols


def print_results(results: list[IngestResult]) -> None:
    print(f"\n{'市场':<9} {'品种':<9} {'周期':<5} {'根数':>6}  区间                         来源")
    print("-" * 108)
    for item in results:
        if item.ok:
            span = f"{item.start} → {item.end}"
            print(f"{item.market:<9} {item.symbol:<9} {item.period:<5} {item.rows:>6}  {span:<28} {item.source}")
        else:
            print(f"{item.market:<9} {item.symbol:<9} {item.period:<5} {'-':>6}  FAIL {item.error[:60]}")


async def main() -> None:
    args = parse_args()
    if not settings.store_enabled:
        print("本地行情库已关闭：QUANT_STORE_ENABLED=false")
        return

    started = time.perf_counter()
    period = Period(args.period)
    effective_start = resolve_history_start(args.start or settings.history_start_date, period)
    if args.market and not args.all_markets:
        market = MarketKey(args.market)
        symbols = parse_symbols(args)
        if not symbols:
            symbols = MARKET_INFO[market].default_symbols
        print(f"入库 {market.value} {len(symbols)} 个品种 · {period.value} · {args.bars} 根")
        results = await ingest_many(
            market,
            symbols,
            period,
            bars=args.bars,
            start=effective_start,
            end=args.end,
            adjust=args.adjust,
            concurrency=args.concurrency,
        )
    else:
        print(f"入库全部市场默认品种 · {period.value} · {args.bars} 根")
        results = await ingest_default_universe(
            period,
            bars=args.bars,
            start=effective_start,
            end=args.end,
            adjust=args.adjust,
            concurrency=args.concurrency,
        )

    print_results(results)
    ok = sum(1 for item in results if item.ok)
    print(f"\n成功 {ok}/{len(results)}，耗时 {time.perf_counter() - started:.1f}s")
    stats = get_store().stats()
    size_mb = stats["size_bytes"] / 1024 / 1024
    print(f"本地库：{stats['series']} 条序列 / {stats['rows']} 根 K 线 / {size_mb:.2f} MB → {stats['root']}")

    if args.verify:
        from app.services.market.registry import get_adapter  # noqa: PLC0415

        print("\n回读校验（应命中 local:parquet）：")
        for item in [row for row in results if row.ok]:
            response = await get_adapter(item.market).kline(item.symbol, Period(item.period), limit=5)
            flag = "OK" if response.source.startswith("local") else "MISS"
            print(f"  [{flag}] {item.market:<9} {item.symbol:<9} {item.period:<5} ← {response.source}")


if __name__ == "__main__":
    asyncio.run(main())
