"""聚焦动量区间的非重叠三网格寻优，找参数平台而非单点。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from backtest import ROUND_TRIP_COST, TRAIN_END, VALID_START, load_panel
from optimize_v2 import Combo, _benchmark_arrays, _eligible, _exit_returns, _ranks, _score

ROOT = Path(__file__).resolve().parent
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class Result:
    combo: Combo
    train: float
    validation: float
    full: float
    max_dd: float
    sharpe: float
    trades: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "params": self.combo.as_dict(),
            "train": round(self.train, 4),
            "validation": round(self.validation, 4),
            "full": round(self.full, 4),
            "max_dd": round(self.max_dd, 4),
            "sharpe": round(self.sharpe, 3),
            "trades": self.trades,
        }


def summarize(values: np.ndarray, dates: list[str]) -> tuple[float, float, float, float]:
    equity = np.cumprod(1 + values)
    peak = np.maximum.accumulate(equity)
    dd = float((equity / peak - 1).min()) if len(values) else 0.0
    years = (
        (np.datetime64(dates[-1]) - np.datetime64(dates[0])) / np.timedelta64(365, "D")
        if len(dates) > 1
        else 1
    )
    annual = float(equity[-1] ** (1 / years) - 1) if years > 0 and equity[-1] > 0 else -1.0
    vol = float(values.std(ddof=1) * np.sqrt(max(1.0, len(values) / years))) if len(values) > 1 else 0.0
    sharpe = (float(values.mean()) * len(values) / years - 0.02) / vol if vol > 0 else 0.0
    return float(equity[-1] - 1), dd, float(sharpe), annual


def evaluate(
    panel,
    combo: Combo,
    score: np.ndarray,
    eligible: np.ndarray,
    returns: np.ndarray,
) -> Result:
    dates = panel.dates
    values: list[float] = []
    trade_dates: list[str] = []
    next_free = 0
    for row in range(len(dates) - combo.hold):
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
        values.append(float(np.mean([returns[row, c] for c in picks])) - ROUND_TRIP_COST)
        trade_dates.append(dates[row].strftime("%Y-%m-%d"))
        next_free = row + combo.hold
    if not values:
        return Result(combo, 0, 0, 0, 0, 0, 0)
    arr = np.array(values)
    train_mask = np.array([d <= TRAIN_END.strftime("%Y-%m-%d") for d in trade_dates])
    valid_mask = np.array([d >= VALID_START.strftime("%Y-%m-%d") for d in trade_dates])
    train = float(np.prod(1 + arr[train_mask]) - 1) if train_mask.any() else 0.0
    valid = float(np.prod(1 + arr[valid_mask]) - 1) if valid_mask.any() else 0.0
    full, dd, sharpe, _ = summarize(arr, trade_dates)
    return Result(combo, train, valid, full, dd, sharpe, len(arr))


def main() -> None:
    panel = load_panel()
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = _exit_returns(panel, 3)
    results: list[Result] = []
    combos = [
        Combo("momentum", top_n, vol, pos, 50.0, rsi, mom, amount, regime, macd, 3)
        for top_n, vol, pos, rsi, mom, amount, macd, regime in product(
            (2, 3, 4),
            (1.4, 1.5, 1.6),
            (0.6, 0.65, 0.7, 0.75),
            (85.0, 88.0, 90.0),
            (0.03, 0.05, 0.07),
            (5e7, 1e8, 2e8),
            (0, 1),
            (1, 2),
        )
    ]
    print(f"组合 {len(combos)}")
    for index, combo in enumerate(combos, start=1):
        score = _score(ranks, combo.direction)
        eligible = _eligible(panel, combo, regimes[combo.regime])
        results.append(evaluate(panel, combo, score, eligible, returns))
        if index % 500 == 0:
            print(f"  {index}/{len(combos)}")

    ordered = sorted(results, key=lambda item: (item.validation, item.train), reverse=True)
    hits = [item for item in ordered if item.full >= 0.5 and item.train > 0 and item.validation > 0]
    print("验证期前 10:")
    for item in ordered[:10]:
        print(item.as_dict())
    print(f"\n全样本>=50% 且训练/验证均正：{len(hits)}")
    for item in hits[:10]:
        print(item.as_dict())

    # 参数平台：在最优组合附近，检查邻域是否也保持正收益。
    best = ordered[0]
    neighbors = []
    for dv in (-0.1, 0.0, 0.1):
        for dp in (-0.05, 0.0, 0.05):
            for dr in (-3.0, 0.0, 3.0):
                combo = Combo(
                    best.combo.direction,
                    best.combo.top_n,
                    round(best.combo.vol + dv, 2),
                    round(best.combo.pos + dp, 2),
                    best.combo.rsi_low,
                    best.combo.rsi_high + dr,
                    best.combo.mom,
                    best.combo.amount,
                    best.combo.regime,
                    best.combo.macd,
                    best.combo.hold,
                )
                score = _score(ranks, combo.direction)
                eligible = _eligible(panel, combo, regimes[combo.regime])
                neighbors.append(evaluate(panel, combo, score, eligible, returns).as_dict())
    print("\n最优组合邻域:")
    for item in neighbors:
        print(item)

    payload = {
        "generated_at": datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
        "grid": len(combos),
        "top_validation": [item.as_dict() for item in ordered[:50]],
        "hits": [item.as_dict() for item in hits[:50]],
        "hits_count": len(hits),
        "best": best.as_dict(),
        "neighbors": neighbors,
    }
    (ROOT / "results" / "optimize_v3.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
