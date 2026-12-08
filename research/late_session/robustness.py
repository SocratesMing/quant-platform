"""对 hold=3 的高收益组合做稳健性复核：相位、参数敏感性、成本压力。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from backtest import ROUND_TRIP_COST, TRAIN_END, VALID_START, load_panel
from optimize_v2 import Combo, _benchmark_arrays, _eligible, _exit_returns, _ranks, _score

ROOT = Path(__file__).resolve().parent
BASE = Combo(
    direction="momentum",
    top_n=1,
    vol=1.5,
    pos=0.6,
    rsi_low=50.0,
    rsi_high=90.0,
    mom=0.02,
    amount=1e8,
    regime=1,
    macd=1,
    hold=3,
)


def simulate(panel, combo: Combo, phase: int = 0, cost: float = ROUND_TRIP_COST) -> dict[str, Any]:
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = _exit_returns(panel, combo.hold)
    score = _score(ranks, combo.direction)
    eligible = _eligible(panel, combo, regimes[combo.regime])
    dates = panel.dates
    trades: list[dict[str, Any]] = []
    next_free = phase
    for row in range(phase, len(dates) - combo.hold):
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
        value = float(np.mean([returns[row, col] for col in picks])) - cost
        trades.append({"date": dates[row].strftime("%Y-%m-%d"), "ret": value, "symbols": [panel.symbols[c] for c in picks]})
        next_free = row + combo.hold

    if not trades:
        return {"trades": 0, "total_return": 0.0}
    values = np.array([item["ret"] for item in trades])
    equity = np.cumprod(1 + values)
    peak = np.maximum.accumulate(equity)
    dd = equity / peak - 1
    years = (np.datetime64(trades[-1]["date"]) - np.datetime64(trades[0]["date"])) / np.timedelta64(365, "D")
    annual = (equity[-1]) ** (1 / years) - 1 if years > 0 else 0.0
    trades_per_year = len(values) / years if years > 0 else 0
    vol = values.std(ddof=1) * np.sqrt(max(1.0, trades_per_year))
    sharpe = (values.mean() * trades_per_year - 0.02) / vol if vol > 0 else 0.0
    wins = values[values > 0]
    losses = values[values <= 0]
    yearly: dict[str, float] = {}
    for year in sorted({item["date"][:4] for item in trades}):
        subset = np.array([item["ret"] for item in trades if item["date"].startswith(year)])
        yearly[year] = round(float(np.prod(1 + subset) - 1), 4)
    train = np.array([item["ret"] for item in trades if item["date"] <= TRAIN_END.strftime("%Y-%m-%d")])
    valid = np.array([item["ret"] for item in trades if item["date"] >= VALID_START.strftime("%Y-%m-%d")])
    return {
        "trades": int(len(values)),
        "total_return": round(float(equity[-1] - 1), 4),
        "annual_return": round(float(annual), 4),
        "max_drawdown": round(float(dd.min()), 4),
        "sharpe": round(float(sharpe), 3),
        "win_rate": round(float((values > 0).mean()), 4),
        "avg_trade_bp": round(float(values.mean() * 1e4), 2),
        "profit_factor": round(float(wins.sum() / abs(losses.sum())), 3) if len(losses) and losses.sum() else 0.0,
        "train_return": round(float(np.prod(1 + train) - 1), 4) if len(train) else 0.0,
        "validation_return": round(float(np.prod(1 + valid) - 1), 4) if len(valid) else 0.0,
        "yearly": yearly,
        "trade_list": trades,
    }


def main() -> None:
    panel = load_panel()
    base_phase = [simulate(panel, BASE, phase) for phase in range(BASE.hold)]
    print("=== 相位敏感性 ===")
    for phase, item in enumerate(base_phase):
        print(phase, json.dumps(item, ensure_ascii=False))

    print("\n=== 成本压力（phase=0）===")
    for cost in (0.0015, 0.0025, 0.0040, 0.0060):
        print(round(cost * 1e4, 1), simulate(panel, BASE, 0, cost)["total_return"])

    print("\n=== 单参数敏感性 ===")
    variants: list[tuple[str, Combo]] = []
    for vol in (1.2, 1.3, 1.5, 1.7, 2.0):
        variants.append((f"vol={vol}", replace(BASE, vol=vol)))
    for pos in (0.5, 0.55, 0.6, 0.65, 0.7):
        variants.append((f"pos={pos}", replace(BASE, pos=pos)))
    for mom in (0.0, 0.01, 0.02, 0.03, 0.05):
        variants.append((f"mom={mom}", replace(BASE, mom=mom)))
    for rsi_high in (80.0, 85.0, 90.0):
        variants.append((f"rsi_high={rsi_high}", replace(BASE, rsi_high=rsi_high)))
    for amount in (5e7, 1e8, 2e8):
        variants.append((f"amount={amount:g}", replace(BASE, amount=amount)))
    for macd in (0, 1):
        variants.append((f"macd={macd}", replace(BASE, macd=macd)))
    for regime in (1, 2, 4, 5):
        variants.append((f"regime={regime}", replace(BASE, regime=regime)))
    for top_n in (1, 2, 3):
        variants.append((f"top_n={top_n}", replace(BASE, top_n=top_n)))
    rows = []
    for label, combo in variants:
        metrics = simulate(panel, combo, 0)
        rows.append(
            {
                "variant": label,
                "trades": metrics["trades"],
                "train": metrics["train_return"],
                "validation": metrics["validation_return"],
                "full": metrics["total_return"],
                "max_dd": metrics["max_drawdown"],
            }
        )
        print(label, rows[-1])

    (ROOT / "results" / "robustness.json").write_text(
        json.dumps({"base": base_phase, "sensitivity": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n实盘/相位基准: {json.dumps(base_phase[0], ensure_ascii=False)}")


if __name__ == "__main__":
    main()
