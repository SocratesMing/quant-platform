"""参数/过滤器实验：对比不同确认天数、长周期趋势过滤与阈值。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh import indicators as ind  # noqa: E402
from lh.backtest import run_backtest  # noqa: E402
from lh.continuous import load_continuous  # noqa: E402
from lh.strategy import Params, generate_signals  # noqa: E402


def confirm_filter(raw: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return raw.copy()
    out = np.zeros(len(raw), dtype=int)
    state, pending, count = 0, 0, 0
    for i, t in enumerate(raw):
        t = int(t)
        if t == 0:
            state, pending, count = 0, 0, 0
            out[i] = 0
            continue
        if state == t:
            out[i] = state
            pending, count = 0, 0
            continue
        if state != 0:
            # 反向信号先离场，再等确认
            state, out[i] = 0, 0
            pending, count = t, 1
            continue
        if t == pending:
            count += 1
        else:
            pending, count = t, 1
        if count >= n:
            state, out[i] = t, t
            pending, count = 0, 0
        else:
            out[i] = 0
    return out


def trend_filter(raw: np.ndarray, close: np.ndarray, n: int) -> np.ndarray:
    if n <= 0:
        return raw.copy()
    ema_n = ind.ema(close, n)
    out = raw.copy()
    for i, t in enumerate(raw):
        if np.isnan(ema_n[i]):
            out[i] = 0
        elif t > 0 and close[i] < ema_n[i]:
            out[i] = 0
        elif t < 0 and close[i] > ema_n[i]:
            out[i] = 0
    return out


def evaluate(df, targets, capital=200_000):
    res = run_backtest(
        df, targets, start_date="2024-11-19", end_date="2026-11-19",
        initial_capital=capital, lots=1,
    )
    old = run_backtest(
        df, targets, start_date="2023-01-03", end_date="2024-11-18",
        initial_capital=capital, lots=1,
    )
    return res.metrics, old.metrics


def main() -> None:
    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    close = df["close"].to_numpy(float)
    rows = []
    for threshold in (0.30, 0.40, 0.50):
        if threshold == 0.30:
            base = Params(enter_threshold=threshold)
        else:
            base = Params(enter_threshold=threshold)
        raw, _, _ = generate_signals(df, base)
        for confirm in (1, 2):
            for trend_n in (0, 120, 200):
                t = confirm_filter(raw, confirm)
                t = trend_filter(t, close, trend_n)
                m, old = evaluate(df, t)
                rows.append(
                    {
                        "threshold": threshold,
                        "confirm": confirm,
                        "trend_n": trend_n,
                        "ret_2y": m["total_return"],
                        "dd_2y": m["max_drawdown"],
                        "sharpe_2y": m["sharpe"],
                        "trades_2y": m["trades"],
                        "ret_2023_24": old["total_return"],
                        "dd_2023_24": old["max_drawdown"],
                    }
                )
    table = pd.DataFrame(rows).sort_values(["ret_2y", "ret_2023_24"], ascending=False)
    print(table.to_string(index=False))
    table.to_csv(ROOT / "output" / "experiment_filters.csv", index=False, encoding="utf-8")


if __name__ == "__main__":
    main()
