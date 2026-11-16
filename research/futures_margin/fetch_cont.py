"""拉取各品种“主力连续”日线（新浪），缓存到 hist_cont/，供 HTML 看板使用。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
CACHE = BASE / "hist_cont"
CACHE.mkdir(exist_ok=True)

SKIP = {"l_f", "pp_f", "v_f"}


def symbol(code: str) -> str | None:
    c = code.strip().upper()
    if c in {s.upper() for s in SKIP}:
        return None
    if not c.isalpha():
        return None
    return f"{c}0"


def fetch(sym: str) -> pd.DataFrame | None:
    cache = CACHE / f"{sym}.csv"
    if cache.exists():
        df = pd.read_csv(cache)
        if not df.empty and str(df["date"].iloc[-1]) >= "2026-10-30":
            return df
    for attempt in range(3):
        try:
            df = ak.futures_zh_daily_sina(symbol=sym)
            if df is None or df.empty:
                continue
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df.to_csv(cache, index=False, encoding="utf-8-sig")
            return df
        except Exception:
            time.sleep(1.2 * (attempt + 1))
    return None


def main() -> None:
    fees = pd.read_csv(BASE / "fees.csv")
    fees.columns = [c.strip() for c in fees.columns]
    fees["持仓量"] = pd.to_numeric(fees["持仓量"], errors="coerce")
    main = (
        fees.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
    )
    main = main[main["持仓量"] > 0]
    main["sym"] = main["品种代码"].map(symbol)
    targets = main.dropna(subset=["sym"])
    print("products:", len(main), "continuous targets:", len(targets))

    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(fetch, targets["sym"]))

    ok, fail = [], []
    for sym, df in zip(targets["sym"], res):
        (ok if df is not None else fail).append(sym)
    print("ok:", len(ok), "failed:", len(fail), fail)


if __name__ == "__main__":
    main()
