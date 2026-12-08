"""为尾盘策略补取前复权日线。

原 auction_weekly 数据是未复权价（用于市值/PE），直接用未复权价计算
「收盘 → 次日开盘」会把除权除息日的价格跳空误当成亏损。这里单独补一份
qfq 数据，仅用于收益回测。
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT.parent / "auction_weekly" / "data" / "raw"
OUT_DIR = ROOT / "data" / "qfq"
MANIFEST = ROOT / "data" / "qfq_manifest.json"

ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")
COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount"]


def market_symbol(symbol: str) -> str:
    return ("sh" if symbol.startswith(("5", "6", "9")) else "sz") + symbol


def fetch(symbol: str, start: str, end: str) -> pd.DataFrame:
    last: Exception | None = None
    for attempt in range(3):
        try:
            frame = ak.stock_zh_a_daily(
                symbol=market_symbol(symbol),
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
                adjust="qfq",
            )
            if frame.empty:
                raise RuntimeError("empty")
            frame = frame.copy()
            frame["date"] = pd.to_datetime(frame["date"])
            frame = frame[COLUMNS].dropna(subset=["date", "close"]).drop_duplicates("date")
            return frame.sort_values("date")
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 + attempt * 0.8)
    raise RuntimeError(f"{symbol}: {last}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-07-01")
    parser.add_argument("--end", default=datetime.now(tz=ZoneInfo("Asia/Shanghai")).date().isoformat())
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--reuse-cache", action="store_true")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    symbols = [
        path.stem
        for path in sorted(RAW_DIR.glob("*.csv"))
        if path.stem.startswith(ALLOWED_PREFIXES)
    ]
    if args.limit:
        symbols = symbols[: args.limit]
    print(f"待抓取 {len(symbols)} 只（{args.start} → {args.end}）")

    ok: list[str] = []
    failed: dict[str, str] = {}
    cached = 0

    def one(symbol: str) -> tuple[str, str]:
        path = OUT_DIR / f"{symbol}.csv"
        if args.reuse_cache and path.exists():
            try:
                cached_frame = pd.read_csv(path, usecols=["date"])
                if pd.to_datetime(cached_frame["date"]).max() >= pd.Timestamp(args.end) - pd.Timedelta(days=7):
                    return symbol, "cached"
            except Exception:  # noqa: BLE001
                pass
        try:
            frame = fetch(symbol, args.start, args.end)
            frame.to_csv(path, index=False, encoding="utf-8")
            return symbol, "ok"
        except Exception as exc:  # noqa: BLE001
            return symbol, f"error: {exc}"

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(one, symbol): symbol for symbol in symbols}
        for index, future in enumerate(as_completed(futures), start=1):
            symbol, status = future.result()
            if status in {"ok", "cached"}:
                ok.append(symbol)
                cached += int(status == "cached")
            else:
                failed[symbol] = status
            if index % 50 == 0:
                print(f"  完成 {index}/{len(symbols)}，成功 {len(ok)}，失败 {len(failed)}")

    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(tz=ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
                "start": args.start,
                "end": args.end,
                "symbols": sorted(ok),
                "cached": cached,
                "failed": failed,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"完成：成功 {len(ok)}（缓存 {cached}），失败 {len(failed)}，清单 {MANIFEST}")


if __name__ == "__main__":
    main()
