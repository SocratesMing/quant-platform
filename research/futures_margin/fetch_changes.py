"""拉取各品种主力合约日线，计算当日 / 近5日 / 近20日涨跌幅，缓存为 changes.csv。"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
SRC = BASE / "fees.csv"
OUT = BASE / "changes.csv"
CACHE = BASE / "hist_cache"
CACHE.mkdir(exist_ok=True)

NUM_COLS = ["合约乘数", "做多保证金率", "最新价", "持仓量", "成交量", "1手市值", "上日结算价", "做多1手保证金"]


def sina_symbol(code: str) -> str | None:
    """openctp 合约代码 -> 新浪合约代码（大写下单）。"""
    c = code.strip().upper()
    if c.endswith("F"):  # 月均价期货，新浪无行情
        return None
    m = re.fullmatch(r"([A-Z]+)(\d{3})", c)  # 郑商所 YMM
    if m:
        letters, digits = m.groups()
        y, mm = digits[0], digits[1:]
        return f"{letters}2{y}{mm}"
    if re.fullmatch(r"[A-Z]+\d{4}", c):
        return c
    return None


def fetch(symbol: str) -> pd.DataFrame | None:
    cache = CACHE / f"{symbol}.csv"
    if cache.exists():
        df = pd.read_csv(cache)
        if not df.empty and str(df["date"].iloc[-1]) >= "2026-10-30":
            return df
    for attempt in range(3):
        try:
            df = ak.futures_zh_daily_sina(symbol=symbol)
            if df is None or df.empty:
                continue
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df.to_csv(cache, index=False, encoding="utf-8-sig")
            return df
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def returns(df: pd.DataFrame) -> dict[str, float | None]:
    close = pd.to_numeric(df["close"], errors="coerce").dropna().tolist()
    settle = pd.to_numeric(df["settle"], errors="coerce").tolist()
    if not close:
        return {}
    last = close[-1]
    out: dict[str, float | None] = {"收盘": last, "日期": df["date"].iloc[-1]}
    out["近1日"] = close[-1] / close[-2] - 1 if len(close) >= 2 else None
    out["近5日"] = close[-1] / close[-6] - 1 if len(close) >= 6 else None
    out["近20日"] = close[-1] / close[-21] - 1 if len(close) >= 21 else None
    out["近60日"] = close[-1] / close[-61] - 1 if len(close) >= 61 else None
    # 当日按结算价口径另算（期货惯例）
    if len(settle) >= 2 and settle[-2]:
        out["当日(按昨结算)"] = last / settle[-2] - 1
    return out


def main() -> None:
    df = pd.read_csv(SRC)
    df.columns = [c.strip() for c in df.columns]
    for c in NUM_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    main = (
        df.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
    )
    main["sina"] = main["合约代码"].map(sina_symbol)
    targets = main.dropna(subset=["sina"])
    print("products:", len(main), "with sina symbol:", len(targets))

    with ThreadPoolExecutor(max_workers=8) as ex:
        hist = dict(zip(targets["品种代码"], ex.map(fetch, targets["sina"])))

    rows = []
    for r in main.itertuples():
        h = hist.get(r.品种代码)
        rec = {
            "品种代码": r.品种代码,
            "合约代码": r.合约代码,
            "sina代码": getattr(r, "sina") if isinstance(getattr(r, "sina"), str) else None,
            "最新价": r.最新价,
            "上日结算价": r.上日结算价,
        }
        if h is None or len(h) == 0:
            rec.update({"近1日": None, "近5日": None, "近20日": None, "近60日": None, "当日(按昨结算)": None})
        else:
            rec.update(returns(h))
        # 当日涨跌幅优先用 openctp 的上日结算价
        if rec.get("上日结算价"):
            rec["当日"] = rec["最新价"] / rec["上日结算价"] - 1
        else:
            rec["当日"] = rec.get("近1日")
        rows.append(rec)

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False, encoding="utf-8-sig")
    missing = out[out["近20日"].isna()]["品种代码"].tolist()
    print("written:", OUT, out.shape)
    print("missing 20d:", missing)
    print(out[["品种代码", "当日", "近5日", "近20日", "近60日"]].head(12).to_string(index=False))


if __name__ == "__main__":
    main()

