"""按单账户非重叠持仓复核 hold_days > 1 的收益，避免重叠仓位重复计算。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from backtest import ROUND_TRIP_COST, TRAIN_END, VALID_START, load_panel
from optimize_v2 import Combo, _benchmark_arrays, _eligible, _exit_returns, _ranks, _score

ROOT = Path(__file__).resolve().parent


def portfolio(panel, combo: Combo) -> dict[str, float]:
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = _exit_returns(panel, combo.hold)
    score = _score(ranks, combo.direction)
    eligible = _eligible(panel, combo, regimes[combo.regime])
    dates = panel.dates
    equity = 1.0
    trades: list[tuple[str, float]] = []
    next_free = 0
    for row in range(len(dates) - combo.hold):
        if row < next_free:
            continue
        row_ok = eligible[row]
        if not row_ok.any():
            continue
        candidates = np.where(row_ok, score[row], -np.inf)
        top = np.argpartition(-candidates, combo.top_n - 1)[: combo.top_n]
        picks = [col for col in top if row_ok[col] and returns[row, col] != 0]
        if not picks:
            continue
        value = float(np.mean([returns[row, col] for col in picks])) - ROUND_TRIP_COST
        equity *= 1.0 + value
        trades.append((dates[row].strftime("%Y-%m-%d"), value))
        next_free = row + combo.hold
    curve: list[tuple[str, float]] = []
    running = 1.0
    for day, value in trades:
        running *= 1.0 + value
        curve.append((day, running))
    return {"total_return": equity - 1.0, "trades": len(trades), "curve": curve}


def main() -> None:
    import sys

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results" / "optimize_v2_hold3.json"
    panel = load_panel()
    result = json.loads(path.read_text(encoding="utf-8"))
    for item in result["hits_50pct"][:6]:
        params = item["params"]
        combo = Combo(
            direction=params["direction"],
            top_n=params["top_n"],
            vol=params["vol_threshold"],
            pos=params["close_pos_threshold"],
            rsi_low=params["rsi_low"],
            rsi_high=params["rsi_high"],
            mom=params["mom5_threshold"],
            amount=params["min_amount"],
            regime=params["market_regime"],
            macd=params["macd_filter"],
            hold=params["hold_days"],
        )
        out = portfolio(panel, combo)
        curve = out["curve"]
        full = curve[-1][1] - 1 if curve else 0.0
        train_curve = [v for d, v in curve if d <= TRAIN_END.strftime("%Y-%m-%d")]
        valid_curve = [v for d, v in curve if d >= VALID_START.strftime("%Y-%m-%d")]
        train = train_curve[-1] / 1.0 - 1 if train_curve else 0.0
        valid = (valid_curve[-1] / (train_curve[-1] if train_curve else 1.0) - 1) if valid_curve else 0.0
        print(
            json.dumps(
                {
                    "params": params,
                    "non_overlap_full": round(full, 4),
                    "train": round(train, 4),
                    "validation": round(valid, 4),
                    "trades": out["trades"],
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
