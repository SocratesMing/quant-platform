"""抓取最近可得的 15 分钟线，用于校准 09:30 → 10:00 的早盘漂移。"""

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
OUT_DIR = ROOT / "data" / "m15"
MANIFEST = ROOT / "data" / "m15_manifest.json"
ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")


def fetch(symbol: str) -> pd.DataFrame:
    last: Exception | None = None
    for attempt in range(3):
        try:
            frame = ak.stock_zh_a_hist_min_em(symbol=symbol, period="15", adjust="qfq")
            if frame.empty:
                raise RuntimeError("empty")
            frame = frame.rename(
                columns={
                    "时间": "time",
                    "开盘": "open",
                    "收盘": "close",
                    "最高": "high",
                    "最低": "low",
                    "成交量": "volume",
                    "成交额": "amount",
                }
            )
            frame["time"] = pd.to_datetime(frame["time"])
            return frame[["time", "open", "high", "low", "close", "volume", "amount"]]
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 + attempt * 0.8)
    raise RuntimeError(f"{symbol}: {last}")


def main() -> None:
    parser = argparse.ArgumentParser()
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
    print(f"待抓取 {len(symbols)} 只 15 分钟线")

    ok: dict[str, int] = {}
    failed: dict[str, str] = {}

    def one(symbol: str) -> tuple[str, str, int]:
        path = OUT_DIR / f"{symbol}.csv"
        if args.reuse_cache and path.exists():
            try:
                frame = pd.read_csv(path, usecols=["time"])
                return symbol, "cached", len(frame)
            except Exception:  # noqa: BLE001
                pass
        try:
            frame = fetch(symbol)
            frame.to_csv(path, index=False, encoding="utf-8")
            return symbol, "ok", len(frame)
        except Exception as exc:  # noqa: BLE001
            return symbol, f"error: {exc}", 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(one, symbol): symbol for symbol in symbols}
        for index, future in enumerate(as_completed(futures), start=1):
            symbol, status, rows = future.result()
            if status in {"ok", "cached"}:
                ok[symbol] = rows
            else:
                failed[symbol] = status
            if index % 50 == 0:
                print(f"  完成 {index}/{len(symbols)}，成功 {len(ok)}，失败 {len(failed)}")

    MANIFEST.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(tz=ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
                "symbols": len(ok),
                "failed": failed,
                "rows": ok,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"完成：成功 {len(ok)}，失败 {len(failed)}")


if __name__ == "__main__":
    main()
