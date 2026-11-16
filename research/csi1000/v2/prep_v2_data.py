"""v2 数据准备：为多因子择时准备日频特征（价、量、净值/折溢价、指数量能）。

标的：
- 512100 中证1000ETF（南方，2016 起）
- 159845 中证1000ETF（华夏，2021-03 起），用于跨标的验证

输出（research/csi1000/v2/data/）：
- features_512100.csv
- features_159845.csv
字段：date/open/high/low/close/volume/amount/raw_close/nav/premium/index_close/index_volume

说明：
- close 为份额折算后前复权价（策略用），raw_close 为交易所真实价（算折溢价用）；
- premium = raw_close / 单位净值 - 1，净值于当日收盘后公布，t 日溢价在 t 日收盘后已知，
  策略 t+1 开盘成交，不存在未来函数；
- index_volume 为中证1000指数成交量（大盘/小盘活跃度代理）。
"""

from __future__ import annotations

import time
from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
V2 = BASE
DATA = V2 / "data"
SRC = BASE.parent / "data"
DATA.mkdir(parents=True, exist_ok=True)

START, END = "2020-01-01", "2026-10-27"


def retry(fn, tries: int = 4, wait: float = 3.0):
    last = None
    for attempt in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"  重试 {attempt + 1}/{tries}：{type(exc).__name__}: {str(exc)[:80]}")
            time.sleep(wait * (attempt + 1))
    raise RuntimeError(str(last))


def fetch_nav(code: str) -> pd.DataFrame:
    path = DATA / f"nav_{code}.csv"
    if path.exists():
        frame = pd.read_csv(path, parse_dates=["date"])
        print(f"  {code} 使用本地净值缓存 {path.name}（{len(frame)} 条）")
        return frame[["date", "nav"]]
    print(f"抓取 {code} 单位净值历史（约 2~4 分钟）…")
    frame = retry(lambda: ak.fund_etf_fund_info_em(fund=code, start_date="20200101", end_date="20261107"))
    frame = frame.rename(columns={"净值日期": "date", "单位净值": "nav"})[["date", "nav"]]
    frame["date"] = pd.to_datetime(frame["date"])
    frame["nav"] = pd.to_numeric(frame["nav"], errors="coerce")
    frame = frame.dropna(subset=["nav"]).sort_values("date").reset_index(drop=True)
    frame.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"  {code} 净值 {len(frame)} 条：{frame['date'].min().date()} → {frame['date'].max().date()} -> {path.name}")
    return frame


def fetch_sina(symbol: str) -> pd.DataFrame:
    frame = retry(lambda: ak.fund_etf_hist_sina(symbol=symbol))
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame[["date", "open", "high", "low", "close", "volume", "amount"]].sort_values("date")
    return frame.reset_index(drop=True)


def splice_splits(frame: pd.DataFrame, index: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """按指数当日收益逐次拼接份额折算（严格公式 (1+raw)/(1+idx)）。"""
    merged = frame.merge(index[["date", "close"]].rename(columns={"close": "index_close"}), on="date", how="left")
    merged["raw_ret"] = merged["close"].pct_change()
    merged["idx_ret"] = merged["index_close"].pct_change()
    score = (1 + merged["raw_ret"]) / (1 + merged["idx_ret"]) - 1
    events = list(merged.index[score.abs() > 0.15])
    factors = {event: float(1 + score.loc[event]) for event in events}
    for column in ("open", "high", "low", "close"):
        for event in events:
            merged.loc[: event - 1, column] = merged.loc[: event - 1, column] * factors[event]
    details = [
        {
            "date": str(merged.loc[event, "date"].date()),
            "raw_return": round(float(merged.loc[event, "raw_ret"]), 4),
            "index_return": round(float(merged.loc[event, "idx_ret"]), 4),
            "factor": round(factors[event], 6),
        }
        for event in events
    ]
    return merged, details


def build_features(code: str, raw: pd.DataFrame, index: pd.DataFrame) -> pd.DataFrame:
    nav = fetch_nav(code)
    spliced, details = splice_splits(raw, index)
    print(f"  {code} 折算事件：{details}")
    frame = spliced.merge(nav, on="date", how="left")
    frame = frame.merge(
        index[["date", "volume"]].rename(columns={"volume": "index_volume"}),
        on="date",
        how="left",
    )
    frame["raw_close"] = frame["close"]
    # 原始价：把拼接后的价格逆变换回折算前原始价
    for event in details:
        event_date = pd.Timestamp(event["date"])
        frame.loc[frame["date"] < event_date, "raw_close"] = (
            frame.loc[frame["date"] < event_date, "raw_close"] / event["factor"]
        )
    frame["premium"] = frame["raw_close"] / frame["nav"] - 1
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)].reset_index(drop=True)
    frame = frame[
        ["date", "open", "high", "low", "close", "volume", "amount", "raw_close", "nav", "premium", "index_close", "index_volume"]
    ]
    path = DATA / f"features_{code}.csv"
    frame.to_csv(path, index=False, encoding="utf-8-sig")
    valid = frame["premium"].dropna()
    print(
        f"  {code} 特征 {len(frame)} 行，净值覆盖 {frame['nav'].notna().sum()}，"
        f"premium 中位数 {valid.median():+.4%}，p1~p99 [{valid.quantile(0.01):+.2%}, {valid.quantile(0.99):+.2%}]"
    )
    return frame


def main() -> None:
    index = pd.read_csv(SRC / "csi1000_index_000852.csv", parse_dates=["date"])
    index = index[["date", "close", "volume"]].rename(columns={"close": "close"})
    for code, raw_file, sina in (
        ("512100", SRC / "csi1000_etf_512100.csv", "sh512100"),
        ("159845", SRC / "csi1000_etf_159845_raw.csv", "sz159845"),
    ):
        if raw_file.exists():
            raw = pd.read_csv(raw_file, parse_dates=["date"])
            print(f"{code} 使用本地原始价 {raw_file.name}（{len(raw)} 行）")
        else:
            print(f"{code} 抓取新浪原始价 {sina} …")
            raw = fetch_sina(sina)
            raw.to_csv(raw_file, index=False, encoding="utf-8-sig")
        build_features(code, raw, index)


if __name__ == "__main__":
    main()
