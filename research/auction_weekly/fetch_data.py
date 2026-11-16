"""Fetch raw A-share prices and financial indicators for weekly auction research.

Raw prices are required here because historical market cap must use
``unadjusted price * outstanding_share``. QFQ prices are not suitable for market
cap or PE reconstruction.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
FIN_DIR = DATA_DIR / "financial"
UNIVERSE_FILE = ROOT.parents[1] / "backend" / "data" / "cache" / "research_universe.json"

ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")


def market_prefix(symbol: str) -> str:
    return "sh" if symbol.startswith(("5", "6", "9")) else "sz"


def retry(func, *args, **kwargs):
    last: Exception | None = None
    for attempt in range(4):
        try:
            return func(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.7 + attempt * 0.9 + random.random() * 0.4)
    raise RuntimeError(str(last))


def fetch_prices(symbol: str, start: str, end: str) -> pd.DataFrame:
    frame = retry(
        ak.stock_zh_a_daily,
        symbol=f"{market_prefix(symbol)}{symbol}",
        start_date=start.replace("-", ""),
        end_date=end.replace("-", ""),
        adjust="",
    )
    if frame.empty:
        raise RuntimeError("empty raw prices")
    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame[
        ["date", "open", "high", "low", "close", "volume", "amount", "outstanding_share"]
    ]
    frame = frame.dropna(subset=["date", "close"]).drop_duplicates("date").sort_values("date")
    return frame


def fetch_financial(symbol: str) -> pd.DataFrame:
    frame = retry(ak.stock_financial_analysis_indicator, symbol=symbol, start_year="2022")
    if frame.empty:
        raise RuntimeError("empty financial indicators")
    columns = list(frame.columns)
    output = pd.DataFrame(
        {
            "report_date": pd.to_datetime(frame.iloc[:, 0]),
            # Cumulative diluted EPS for the fiscal year to date.
            "eps_cumulative": pd.to_numeric(frame.iloc[:, 1], errors="coerce"),
            "eps_adjusted_cumulative": pd.to_numeric(frame.iloc[:, 3], errors="coerce"),
        }
    )
    if len(columns) > 7:
        output["ocf_per_share"] = pd.to_numeric(frame.iloc[:, 7], errors="coerce")
    return output.dropna(subset=["report_date"]).sort_values("report_date")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-07-01")
    parser.add_argument(
        "--end",
        default=datetime.now(tz=ZoneInfo("Asia/Shanghai")).date().isoformat(),
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--universe-file", default=str(UNIVERSE_FILE))
    parser.add_argument("--reuse-cache", action="store_true")
    args = parser.parse_args()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    FIN_DIR.mkdir(parents=True, exist_ok=True)

    universe_path = Path(args.universe_file)
    universe = json.loads(universe_path.read_text(encoding="utf-8"))
    symbols = [
        symbol
        for symbol in (universe.get("symbols") or universe.get("stock_universe") or [])
        if str(symbol).startswith(ALLOWED_PREFIXES)
    ]
    print(f"eligible main/GEM symbols: {len(symbols)}")

    price_ok: list[str] = []
    fin_ok: list[str] = []

    def fetch_one(symbol: str) -> tuple[str, str, str]:
        price_error = finance_error = ""
        price_path = RAW_DIR / f"{symbol}.csv"
        fin_path = FIN_DIR / f"{symbol}.csv"
        price_cached = False
        if args.reuse_cache and price_path.exists():
            try:
                cached = pd.read_csv(price_path, usecols=["date"])
                price_cached = (
                    not cached.empty
                    and pd.to_datetime(cached["date"]).max()
                    >= pd.Timestamp(args.end) - pd.Timedelta(days=10)
                )
            except Exception:  # noqa: BLE001
                price_cached = False
        if price_cached:
            price_ok.append(symbol)
        else:
            try:
                price = fetch_prices(symbol, args.start, args.end)
                price.to_csv(price_path, index=False)
                price_ok.append(symbol)
            except Exception as exc:  # noqa: BLE001
                price_error = f"{type(exc).__name__}: {exc}"
        if args.reuse_cache and fin_path.exists():
            fin_ok.append(symbol)
        else:
            try:
                financial = fetch_financial(symbol)
                financial.to_csv(fin_path, index=False)
                fin_ok.append(symbol)
            except Exception as exc:  # noqa: BLE001
                finance_error = f"{type(exc).__name__}: {exc}"
        return symbol, price_error, finance_error

    failures: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(fetch_one, symbol): symbol for symbol in symbols}
        for index, future in enumerate(as_completed(futures), 1):
            symbol, price_error, finance_error = future.result()
            if price_error or finance_error:
                failures.append(
                    {
                        "symbol": symbol,
                        "price_error": price_error,
                        "financial_error": finance_error,
                    }
                )
            if index % 10 == 0 or index == len(symbols):
                print(
                    f"progress {index}/{len(symbols)} price_ok={len(price_ok)} "
                    f"financial_ok={len(fin_ok)}"
                )

    metadata = {
        "generated_at": pd.Timestamp.now().isoformat(),
        "start": args.start,
        "end": args.end,
        "symbols": symbols,
        "price_ok": sorted(price_ok),
        "financial_ok": sorted(fin_ok),
        "failures": failures,
        "universe_metadata": universe.get("metadata")
        or universe.get("universe_metadata", {}),
    }
    (DATA_DIR / "fetch_manifest.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({key: metadata[key] for key in ("price_ok", "financial_ok")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
