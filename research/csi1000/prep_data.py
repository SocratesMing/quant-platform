"""下载中证1000 五年研究数据（指数 + 512100 ETF）。

数据源：新浪财经（akshare 封装），已验证可用且不受东财接口限流影响。
输出（research/csi1000/data/）：
- csi1000_index_000852.csv   中证1000 指数日线（用于信号/基准参考）
- csi1000_etf_512100.csv     中证1000ETF 512100 日线（可交易标的，含成交额）

用法（仓库根目录）：
    backend/.venv/Scripts/python.exe research/csi1000/prep_data.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
START = "2020-01-01"  # 多取一年用于指标预热
END = "2026-10-28"


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.rename(columns={"date": "date"})
    frame["date"] = pd.to_datetime(frame["date"])
    keep = ["date", "open", "high", "low", "close", "volume", "amount"]
    for column in keep:
        if column not in frame.columns:
            frame[column] = 0.0
    frame = frame[keep].sort_values("date").reset_index(drop=True)
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)]
    return frame


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)

    print("下载中证1000指数 sh000852 ...")
    index_frame = _normalize(ak.stock_zh_index_daily(symbol="sh000852"))
    index_frame.to_csv(DATA / "csi1000_index_000852.csv", index=False)
    print(f"  指数 {len(index_frame)} 根：{index_frame['date'].min().date()} → {index_frame['date'].max().date()}")

    print("下载中证1000ETF sh512100 ...")
    etf_frame = _normalize(ak.fund_etf_hist_sina(symbol="sh512100"))
    etf_frame.to_csv(DATA / "csi1000_etf_512100.csv", index=False)
    print(f"  ETF  {len(etf_frame)} 根：{etf_frame['date'].min().date()} → {etf_frame['date'].max().date()}")

    # 五年窗口（最近 5 年 = 2021-10-28 → 2026-10-28）
    for name, frame in (("指数", index_frame), ("ETF", etf_frame)):
        window = frame[frame["date"] >= "2021-10-28"]
        total = window["close"].iloc[-1] / window["close"].iloc[0] - 1
        years = (window["date"].iloc[-1] - window["date"].iloc[0]).days / 365.25
        annual = (1 + total) ** (1 / years) - 1
        print(
            f"{name} 五年窗口 {len(window)} 根：买入持有 {total:+.2%}，"
            f"年化 {annual:+.2%}，收盘 {window['close'].iloc[0]:.2f} → {window['close'].iloc[-1]:.2f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
