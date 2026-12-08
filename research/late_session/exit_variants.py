"""对比不同卖出时点：T+k 开盘 vs T+k 收盘。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from backtest import ROUND_TRIP_COST, load_panel
from optimize_v2 import Combo, _benchmark_arrays, _eligible, _ranks, _score

BASE = Combo("momentum", 1, 1.5, 0.6, 50.0, 90.0, 0.02, 1e8, 5, 1, 3)


def exits(panel, hold: int, mode: str) -> np.ndarray:
    rows, cols = panel.close.shape
    out = np.zeros((rows, cols))
    for col in range(cols):
        for row in range(rows - hold):
            entry = panel.close[row, col]
            if not panel.has_bar[row, col] or entry <= 0:
                continue
            for step in range(hold, hold + 6):
                nxt = row + step
                if nxt >= rows or not panel.has_bar[nxt, col]:
                    continue
                prior = panel.close[nxt - 1, col] if nxt > 0 else entry
                limit_down = round(prior * (1 - panel.limit_pct[nxt, col]), 2)
                price = panel.open_raw[nxt, col] if mode == "open" else panel.close[nxt, col]
                if price > 0 and price > limit_down + 0.004:
                    out[row, col] = price / entry - 1
                    break
    return out


def run(panel, combo: Combo, mode: str) -> dict[str, float]:
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = exits(panel, combo.hold, mode)
    score = _score(ranks, combo.direction)
    eligible = _eligible(panel, combo, regimes[combo.regime])
    equity = 1.0
    count = 0
    next_free = 0
    values: list[float] = []
    for row in range(len(panel.dates) - combo.hold):
        if row < next_free:
            continue
        row_ok = eligible[row]
        if not row_ok.any():
            continue
        masked = np.where(row_ok, score[row], -np.inf)
        top = np.argpartition(-masked, combo.top_n - 1)[: combo.top_n]
        picks = [c for c in top if row_ok[c] and returns[row, c] != 0]
        if not picks:
            continue
        value = float(np.mean([returns[row, c] for c in picks])) - ROUND_TRIP_COST
        values.append(value)
        equity *= 1 + value
        count += 1
        next_free = row + combo.hold
    arr = np.array(values)
    return {
        "trades": count,
        "total_return": round(float(equity - 1), 4),
        "win_rate": round(float((arr > 0).mean()), 3) if count else 0.0,
        "avg_bp": round(float(arr.mean() * 1e4), 1) if count else 0.0,
    }


def main() -> None:
    panel = load_panel()
    for regime in (1, 5):
        for hold in (1, 2, 3):
            for mode in ("open", "close"):
                combo = replace(BASE, regime=regime, hold=hold)
                print(regime, hold, mode, run(panel, combo, mode))


if __name__ == "__main__":
    main()
