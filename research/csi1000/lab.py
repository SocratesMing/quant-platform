"""快速实验：单因子择时族在中证1000ETF 五年样本上的表现。

只做「信号在收盘生成、下一根开盘成交」的日频择时，持仓为 1 或 0（可空仓）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import (  # noqa: E402
    buy_and_hold,
    load_etf,
    load_index,
    make_config,
    run_backtest,
    summary,
)


def sig_ma(frame: pd.DataFrame, n: int, buffer: float = 0.0) -> pd.Series:
    close = frame["close"]
    ma = close.rolling(n, min_periods=n).mean()
    return ((close > ma * (1 + buffer)).astype(float)).fillna(0.0)


def sig_dual_ma(frame: pd.DataFrame, fast: int, slow: int) -> pd.Series:
    close = frame["close"]
    return ((close.rolling(fast, min_periods=fast).mean() > close.rolling(slow, min_periods=slow).mean()).astype(float)).fillna(0.0)


def sig_momentum(frame: pd.DataFrame, lookback: int, smooth: int = 1) -> pd.Series:
    mom = frame["close"].pct_change(lookback)
    if smooth > 1:
        mom = mom.rolling(smooth, min_periods=1).mean()
    return (mom > 0).astype(float).fillna(0.0)


def sig_ma_slope(frame: pd.DataFrame, n: int, slope_n: int = 20) -> pd.Series:
    close = frame["close"]
    ma = close.rolling(n, min_periods=n).mean()
    slope = ma - ma.shift(slope_n)
    return ((close > ma) & (slope > 0)).astype(float).fillna(0.0)


def sig_ma_mom(frame: pd.DataFrame, n: int, lookback: int) -> pd.Series:
    close = frame["close"]
    ma = close.rolling(n, min_periods=n).mean()
    mom = close.pct_change(lookback)
    return ((close > ma) & (mom > 0)).astype(float).fillna(0.0)


def evaluate(frame: pd.DataFrame, signals: pd.Series, config=None, label: str = "") -> dict:
    result = run_backtest(frame, signals, config or make_config())
    m = result["metrics"]
    exposure = float(result["curve"]["position"].mean())
    row = {
        "label": label,
        "total": m["total_return"],
        "annual": m["annual_return"],
        "mdd": m["max_drawdown"],
        "sharpe": m["sharpe_ratio"],
        "calmar": m["calmar_ratio"],
        "trades": m["trade_count"],
        "win": m["win_rate"],
        "exposure": exposure,
        "final": m["final_equity"],
    }
    return row


def main() -> None:
    etf = load_etf()
    rows: list[dict] = []
    rows.append(evaluate(etf, pd.Series(1.0, index=etf.index), label="B&H"))

    for n in (10, 20, 30, 40, 50, 60, 80, 100, 120, 150, 180, 200, 250):
        rows.append(evaluate(etf, sig_ma(etf, n), label=f"MA{n}"))
    for fast, slow in ((5, 20), (10, 30), (10, 60), (20, 60), (20, 120), (30, 120), (50, 200), (20, 250)):
        rows.append(evaluate(etf, sig_dual_ma(etf, fast, slow), label=f"DMA{fast}/{slow}"))
    for lb in (10, 20, 40, 60, 120, 250):
        rows.append(evaluate(etf, sig_momentum(etf, lb), label=f"MOM{lb}"))
    for n in (50, 100, 150, 200):
        rows.append(evaluate(etf, sig_ma_slope(etf, n), label=f"MA{n}+slope"))
        rows.append(evaluate(etf, sig_ma_mom(etf, n, 20), label=f"MA{n}+MOM20"))

    table = pd.DataFrame(rows).sort_values("annual", ascending=False)
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
