"""红利低波 ETF（512890）持仓信号：估值极端减仓 + 长期底仓 + 回撤加仓。

用法（仓库根目录，backend venv）：
    # 最新信号
    backend/.venv/Scripts/python.exe research/dividend_lowvol/signal_today.py
    # 历史回放某一天
    backend/.venv/Scripts/python.exe research/dividend_lowvol/signal_today.py --date 2024-10-31
    # 输出 JSON
    backend/.venv/Scripts/python.exe research/dividend_lowvol/signal_today.py --json

规则（月度调仓；信号用 t-1 收盘及更早数据，t 日开盘执行）：
- 中证红利低波动指数（H30269）滚动 PE 的 3 年分位 ≥ 95% → 目标仓位 0%（清仓避险）；
- 否则若 512890 收盘较 252 日最高点回撤 ≥ 8% → 目标仓位 95%（回撤加仓）；
- 否则 → 目标仓位 70%（长期底仓）。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import akshare as ak
import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
LOG_FILE = BASE / "signals_log.csv"
PE_THRESHOLD = 0.95
DD_THRESHOLD = 0.08
BASE_WEIGHT = 0.70
ADD_WEIGHT = 0.95
PE_WINDOW = 756
DD_WINDOW = 252


def fetch_etf() -> pd.DataFrame:
    frame = ak.fund_etf_hist_sina(symbol="sh512890")
    frame["date"] = pd.to_datetime(frame["date"])
    for column in ("open", "high", "low", "close", "volume", "amount"):
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.sort_values("date").reset_index(drop=True)
    return frame[["date", "open", "high", "low", "close", "volume", "amount"]]


def fetch_pe(start: str, end: str) -> pd.DataFrame:
    start_compact = pd.Timestamp(start).strftime("%Y%m%d")
    end_compact = pd.Timestamp(end).strftime("%Y%m%d")
    index = ak.stock_zh_index_hist_csindex(symbol="H30269", start_date=start_compact, end_date=end_compact)
    index["date"] = pd.to_datetime(index["日期"])
    index["pe"] = pd.to_numeric(index["滚动市盈率"], errors="coerce")
    return index[["date", "pe"]].dropna().sort_values("date").reset_index(drop=True)


def build_panel(end_date: str | None) -> pd.DataFrame:
    etf = fetch_etf()
    end = end_date or datetime.now().strftime("%Y-%m-%d")
    etf = etf[etf["date"] <= end].reset_index(drop=True)
    start = (etf["date"].iloc[0] - pd.Timedelta(days=1200)).strftime("%Y-%m-%d")
    pe = fetch_pe(start, end)
    panel = etf.merge(pe, on="date", how="left")
    panel["pe"] = panel["pe"].ffill()
    return panel


def rolling_percentile(series: pd.Series, window: int) -> pd.Series:
    values = series.to_numpy()
    out = np.full(len(values), np.nan)
    for i in range(len(values)):
        hist = values[max(0, i - window + 1) : i + 1]
        hist = hist[~np.isnan(hist)]
        if len(hist) < 252 or np.isnan(values[i]):
            continue
        out[i] = (hist < values[i]).mean()
    return pd.Series(out, index=series.index)


def target_weight(pe_pct: float, drawdown: float) -> tuple[float, str]:
    if pe_pct == pe_pct and pe_pct >= PE_THRESHOLD:
        return 0.0, f"中证红利低波 PE 3年分位 {pe_pct:.1%} ≥ 95%，估值极端高估 → 清仓避险"
    if drawdown == drawdown and drawdown <= -DD_THRESHOLD:
        return ADD_WEIGHT, f"相对 252 日高点回撤 {drawdown:.2%} ≥ 8% → 回撤加仓至 95%"
    return BASE_WEIGHT, f"估值与回撤均未触发 → 维持 70% 长期底仓（PE 分位 {pe_pct:.1%}，回撤 {drawdown:.2%}）"


def signal_for(panel: pd.DataFrame) -> dict:
    panel = panel.copy()
    panel["pe_pct"] = rolling_percentile(panel["pe"], PE_WINDOW)
    panel["dd"] = panel["close"] / panel["close"].rolling(DD_WINDOW, min_periods=60).max() - 1
    row = panel.iloc[-1]
    weight, reason = target_weight(row["pe_pct"], row["dd"])

    # 上一交易日的目标仓位（用于给出「持有/加仓/减仓/清仓」动作）
    if len(panel) >= 2:
        prev = panel.iloc[-2]
        prev_weight, _ = target_weight(prev["pe_pct"], prev["dd"])
    else:
        prev_weight = weight
    if weight == 0 and prev_weight > 0:
        action = "清仓"
    elif weight > prev_weight + 1e-9:
        action = "加仓"
    elif weight < prev_weight - 1e-9:
        action = "减仓"
    else:
        action = "持有"

    return {
        "date": str(row["date"].date()),
        "close": round(float(row["close"]), 4),
        "drawdown_252": round(float(row["dd"]), 5) if row["dd"] == row["dd"] else None,
        "pe": round(float(row["pe"]), 2) if row["pe"] == row["pe"] else None,
        "pe_pct_3y": round(float(row["pe_pct"]), 4) if row["pe_pct"] == row["pe_pct"] else None,
        "target_weight": weight,
        "prev_target_weight": prev_weight,
        "action": action,
        "reason": reason,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="红利低波 ETF 持仓信号")
    parser.add_argument("--date", default=None, help="回放日期 YYYY-MM-DD（默认最新）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    panel = build_panel(args.date)
    result = signal_for(panel)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"=== 红利低波ETF（512890）持仓信号 · {result['date']} ===")
        dd_text = f"{result['drawdown_252']:+.2%}" if result["drawdown_252"] is not None else "N/A"
        pct_text = f"{result['pe_pct_3y']:.1%}" if result["pe_pct_3y"] is not None else "N/A"
        print(f"收盘 {result['close']} | 252日回撤 {dd_text} | 中证红利低波 PE {result['pe']} | 3年PE分位 {pct_text}")
        print(f"目标仓位：{result['target_weight']:.0%}（上一交易日目标 {result['prev_target_weight']:.0%}）")
        print(f"动作：{result['action']}")
        print(f"原因：{result['reason']}")

    if not LOG_FILE.exists() or args.date is None:
        frame = pd.DataFrame([result])
        frame["generated_at"] = datetime.now().isoformat(timespec="seconds")
        frame.to_csv(LOG_FILE, mode="a", header=not LOG_FILE.exists(), index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()


