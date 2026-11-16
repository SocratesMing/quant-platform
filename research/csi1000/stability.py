"""候选策略的年度/分段稳定性分析。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import load_etf, make_config, run_backtest  # noqa: E402
from lab import (  # noqa: E402
    sig_dual_ma,
    sig_ma,
    sig_ma_mom,
    sig_ma_slope,
    sig_momentum,
)

CONFIG = make_config()


def curve(frame: pd.DataFrame, signals: pd.Series) -> pd.DataFrame:
    result = run_backtest(frame, signals, CONFIG)
    df = result["curve"].copy()
    df["date"] = pd.to_datetime(df["date"])
    return df


def yearly(df: pd.DataFrame) -> pd.Series:
    df = df.set_index("date")
    out = {}
    for year, part in df.groupby(df.index.year):
        out[year] = part["equity"].iloc[-1] / part["equity"].iloc[0] - 1
    return pd.Series(out)


def subperiod(df: pd.DataFrame, start: str, end: str) -> tuple[float, float]:
    part = df[(df["date"] >= start) & (df["date"] <= end)]
    total = part["equity"].iloc[-1] / part["equity"].iloc[0] - 1
    days = (part["date"].iloc[-1] - part["date"].iloc[0]).days
    annual = (1 + total) ** (365.25 / days) - 1
    return total, annual


def main() -> None:
    etf = load_etf()
    candidates = {
        "B&H": pd.Series(1.0, index=etf.index),
        "MOM10": sig_momentum(etf, 10),
        "MA10": sig_ma(etf, 10),
        "MA20": sig_ma(etf, 20),
        "MA40": sig_ma(etf, 40),
        "MA60": sig_ma(etf, 60),
        "DMA5/20": sig_dual_ma(etf, 5, 20),
        "MA50+slope": sig_ma_slope(etf, 50),
        "MA200": sig_ma(etf, 200),
    }
    rows = []
    for label, signals in candidates.items():
        df = curve(etf, signals)
        total = df["equity"].iloc[-1] / df["equity"].iloc[0] - 1
        ann = (1 + total) ** (365.25 / (df["date"].iloc[-1] - df["date"].iloc[0]).days) - 1
        t1, a1 = subperiod(df, "2021-10-28", "2024-04-30")
        t2, a2 = subperiod(df, "2024-05-01", "2026-10-28")
        yr = yearly(df)
        rows.append(
            {
                "label": label,
                "annual": ann,
                "IS_2021_2024": a1,
                "OOS_2024_2026": a2,
                "exposure": df["position"].mean(),
                **{str(k): v for k, v in yr.items()},
            }
        )
    table = pd.DataFrame(rows).sort_values("annual", ascending=False)
    pd.set_option("display.width", 250)
    pd.set_option("display.float_format", lambda x: f"{x:+.3f}")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
