"""检查隔夜收益的市场状态依赖：年度、月度、基准涨跌与均线状态。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from backtest import BENCHMARK_FILE, FULL_START, load_panel

ROOT = Path(__file__).resolve().parent


def main() -> None:
    panel = load_panel()
    dates = panel.dates
    start = int(np.searchsorted(dates, FULL_START))
    ret = panel.trade_return[start:-1]
    ind = {key: value[start:-1] for key, value in panel.indicators.items()}
    base = (
        panel.has_bar[start:-1]
        & (panel.close[start:-1] > 0)
        & (panel.volume[start:-1] > 0)
        & (panel.amount[start:-1] >= 5e7)
        & ind["not_limit"]
    )
    mask = base & np.isfinite(ret)
    daily_mean = np.where(mask, ret, np.nan)
    with np.errstate(invalid="ignore"):
        market_overnight = np.nanmean(daily_mean, axis=1)
    trade_dates = dates[start:-1]

    bench = pd.read_parquet(BENCHMARK_FILE)
    bench["time"] = pd.to_datetime(bench["time"])
    bench = bench.drop_duplicates("time").set_index("time").sort_index()
    close = bench["close"].reindex(dates).ffill()
    bench_ret = close.pct_change().reindex(trade_dates).to_numpy()
    bench_ma20 = close.rolling(20).mean().reindex(trade_dates).to_numpy()
    bench_close = close.reindex(trade_dates).to_numpy()
    regime = bench_close > bench_ma20
    bench_ret = np.nan_to_num(bench_ret, nan=0.0)

    frame = pd.DataFrame(
        {
            "date": trade_dates,
            "overnight_bp": market_overnight * 1e4,
            "bench_ret": bench_ret,
            "regime": regime,
            "weekday": trade_dates.dayofweek,
            "count": np.isfinite(daily_mean).sum(axis=1),
        }
    )
    frame = frame[frame["count"] >= 50].copy()

    def stats(group: pd.DataFrame) -> dict[str, float]:
        values = group["overnight_bp"].dropna()
        if values.empty:
            return {}
        return {
            "days": int(len(values)),
            "mean_bp": round(float(values.mean()), 2),
            "median_bp": round(float(values.median()), 2),
            "win_rate": round(float((values > 0).mean()), 3),
            "t_stat": round(float(values.mean() / (values.std(ddof=1) / np.sqrt(len(values)))), 2),
        }

    yearly = {str(year): stats(group) for year, group in frame.groupby(frame["date"].dt.year)}
    monthly = {
        str(period): stats(group) for period, group in frame.groupby(frame["date"].dt.to_period("M"))
    }
    weekday = {str(day): stats(group) for day, group in frame.groupby("weekday")}
    frame["regime_label"] = np.where(frame["regime"], "基准>MA20", "基准<MA20")
    by_regime = {label: stats(group) for label, group in frame.groupby("regime_label")}
    frame["bench_quintile"] = pd.qcut(frame["bench_ret"], 5, labels=["B1", "B2", "B3", "B4", "B5"])
    by_bench = {str(label): stats(group) for label, group in frame.groupby("bench_quintile")}

    print("全部:", stats(frame))
    print("年度:", yearly)
    print("基准状态:", by_regime)
    print("基准当日涨跌分组:", by_bench)
    print("星期:", weekday)
    print("\n月度(mean_bp):")
    print(frame.groupby(frame["date"].dt.to_period("M"))["overnight_bp"].mean().round(2).to_string())

    out = {
        "all": stats(frame),
        "yearly": yearly,
        "monthly": monthly,
        "weekday": weekday,
        "regime": by_regime,
        "bench_quintile": by_bench,
    }
    (ROOT / "results" / "regime_scan.json").write_text(
        pd.Series(out).to_json(force_ascii=False, indent=2),
        encoding="utf-8",
    )
    frame.to_csv(ROOT / "results" / "daily_overnight.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
