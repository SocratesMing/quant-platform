"""用最近 35 个交易日的 15 分钟线校准 14:00/14:15 买入、09:30/10:00/10:30 卖出的差异。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from backtest import ROUND_TRIP_COST, load_panel

ROOT = Path(__file__).resolve().parent
M15_DIR = ROOT / "data" / "m15"


def _daily_points(symbol: str) -> pd.DataFrame:
    path = M15_DIR / f"{symbol}.csv"
    if not path.exists():
        return pd.DataFrame()
    frame = pd.read_csv(path)
    frame["time"] = pd.to_datetime(frame["time"])
    frame["date"] = frame["time"].dt.normalize()
    frame["clock"] = frame["time"].dt.strftime("%H:%M")
    rows: list[dict[str, object]] = []
    for date, group in frame.groupby("date"):
        group = group.sort_values("time")
        by_clock = {row.clock: row for row in group.itertuples()}
        first = group.iloc[0]
        rows.append(
            {
                "date": date,
                "open_0930": float(first["open"]),
                "p_1000": float(by_clock["10:00"].close) if "10:00" in by_clock else np.nan,
                "p_1030": float(by_clock["10:30"].close) if "10:30" in by_clock else np.nan,
                "p_1400": float(by_clock["14:00"].close) if "14:00" in by_clock else np.nan,
                "p_1415": float(by_clock["14:15"].close) if "14:15" in by_clock else np.nan,
                "p_1500": float(by_clock["15:00"].close) if "15:00" in by_clock else np.nan,
            }
        )
    return pd.DataFrame(rows).set_index("date").sort_index()


def _stats(values: np.ndarray) -> dict[str, float]:
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return {}
    return {
        "samples": int(len(values)),
        "mean_bp": round(float(values.mean()) * 1e4, 2),
        "median_bp": round(float(np.median(values)) * 1e4, 2),
        "win_rate_gross": round(float((values > 0).mean()), 4),
        "win_rate_net": round(float((values > ROUND_TRIP_COST).mean()), 4),
        "t_stat": round(float(values.mean() / (values.std(ddof=1) / np.sqrt(len(values)))), 2),
    }


def main() -> None:
    panel = load_panel()
    index = {symbol: i for i, symbol in enumerate(panel.symbols)}
    date_index = {date: i for i, date in enumerate(panel.dates)}

    records: list[dict[str, object]] = []
    for symbol in panel.symbols:
        points = _daily_points(symbol)
        if points.empty:
            continue
        col = index[symbol]
        dates = list(points.index)
        for i, date in enumerate(dates[:-1]):
            if date not in date_index:
                continue
            row = date_index[date]
            nxt = dates[i + 1]
            if nxt not in date_index:
                continue
            if not panel.has_bar[row, col]:
                continue
            if panel.indicators["not_limit"][row, col] is False:
                continue
            if panel.amount[row, col] < 5e7:
                continue
            entry_1415 = points.loc[date, "p_1415"]
            entry_close = points.loc[date, "p_1500"]
            entry = entry_1415 if np.isfinite(entry_1415) else entry_close
            if not np.isfinite(entry) or entry <= 0:
                continue
            exits = {
                "09:30": points.loc[nxt, "open_0930"],
                "10:00": points.loc[nxt, "p_1000"],
                "10:30": points.loc[nxt, "p_1030"],
            }
            for label, exit_price in exits.items():
                if not np.isfinite(exit_price) or exit_price <= 0:
                    continue
                records.append(
                    {
                        "symbol": symbol,
                        "date": date,
                        "exit": label,
                        "ret": exit_price / entry - 1.0,
                        "vol_ratio": panel.indicators["vol_ratio"][row, col],
                        "close_pos": panel.indicators["close_pos"][row, col],
                        "rsi6": panel.indicators["rsi6"][row, col],
                        "atr_pct": panel.indicators["atr_pct"][row, col],
                        "amount": panel.amount[row, col],
                    }
                )

    frame = pd.DataFrame(records).dropna(subset=["ret"])
    result: dict[str, object] = {
        "window": [
            str(frame["date"].min().date()) if len(frame) else "",
            str(frame["date"].max().date()) if len(frame) else "",
        ],
        "entry": "14:15 bar close（无 14:15 用 15:00 收盘）",
        "overall": {},
        "by_exit": {},
        "by_factor_quintile": {},
        "cost_round_trip_bp": ROUND_TRIP_COST * 1e4,
    }
    for label, group in frame.groupby("exit"):
        result["by_exit"][label] = _stats(group["ret"].to_numpy())
    result["overall"] = result["by_exit"]

    for factor in ("vol_ratio", "close_pos", "rsi6", "atr_pct"):
        buckets: dict[str, object] = {}
        group_1000 = frame[frame["exit"] == "10:00"].copy()
        if group_1000.empty:
            continue
        group_1000["quintile"] = pd.qcut(group_1000[factor], 5, labels=["Q1", "Q2", "Q3", "Q4", "Q5"], duplicates="drop")
        for label, sub in group_1000.groupby("quintile", observed=True):
            buckets[str(label)] = _stats(sub["ret"].to_numpy())
        result["by_factor_quintile"][factor] = buckets

    out = ROOT / "results" / "intraday_check.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    frame.to_csv(ROOT / "results" / "intraday_records.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
