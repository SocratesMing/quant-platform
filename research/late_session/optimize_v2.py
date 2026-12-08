"""尾盘策略第二轮寻优：方向、阈值、持仓数与市场状态。

严格口径：T 日收盘买入，T+1 开盘卖出；训练/验证按时间切分。
目标：验证期收益优先，其次全样本；同时检查是否达到 50%。
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import talib
from backtest import (
    BENCHMARK_FILE,
    FULL_START,
    ROUND_TRIP_COST,
    TRAIN_END,
    VALID_START,
    Panel,
    _metrics,
    _slice,
    load_panel,
)

ROOT = Path(__file__).resolve().parent
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class Combo:
    direction: str
    top_n: int
    vol: float
    pos: float
    rsi_low: float
    rsi_high: float
    mom: float
    amount: float
    regime: int
    macd: int
    hold: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "top_n": self.top_n,
            "vol_threshold": self.vol,
            "close_pos_threshold": self.pos,
            "rsi_low": self.rsi_low,
            "rsi_high": self.rsi_high,
            "mom5_threshold": self.mom,
            "min_amount": self.amount,
            "market_regime": self.regime,
            "macd_filter": self.macd,
            "hold_days": self.hold,
        }


def _benchmark_arrays(panel: Panel) -> dict[str, np.ndarray]:
    frame = pd.read_parquet(BENCHMARK_FILE)
    frame["time"] = pd.to_datetime(frame["time"])
    frame = frame.drop_duplicates("time").set_index("time").sort_index()
    close = frame["close"].reindex(panel.dates).ffill()
    values = close.to_numpy(dtype="float64")
    ma20 = talib.SMA(values, 20)
    ma60 = talib.SMA(values, 60)
    ret5 = pd.Series(values, index=panel.dates).pct_change(5).to_numpy()
    ret20 = pd.Series(values, index=panel.dates).pct_change(20).to_numpy()
    regimes = {
        0: np.ones(len(panel.dates), dtype=bool),
        1: values > ma20,
        2: (values > ma20) & (ma20 > ma60),
        3: np.nan_to_num(ret5) > 0,
        4: np.nan_to_num(ret20) > 0,
        5: (values > ma20) & (np.nan_to_num(ret5) > 0),
        6: values > ma60,
    }
    for mask in regimes.values():
        mask[np.isnan(values)] = False
    return regimes


def _exit_returns(panel: Panel, hold: int) -> np.ndarray:
    """T 收盘买、T+hold 开盘卖；跌停/停牌最多顺延 5 日。"""
    rows, cols = panel.close.shape
    out = np.zeros((rows, cols), dtype="float64")
    pct = panel.limit_pct
    for col in range(cols):
        for row in range(rows - hold):
            entry = panel.close[row, col]
            if not panel.has_bar[row, col] or entry <= 0:
                continue
            for step in range(hold, hold + 6):
                nxt = row + step
                if nxt >= rows:
                    break
                if not panel.has_bar[nxt, col]:
                    continue
                prior = panel.close[nxt - 1, col] if nxt > 0 else entry
                limit_down = round(prior * (1 - pct[nxt, col]), 2)
                exit_price = panel.open_raw[nxt, col]
                if exit_price > 0 and exit_price > limit_down + 0.004:
                    out[row, col] = exit_price / entry - 1.0
                    break
    return out


def _ranks(panel: Panel) -> dict[str, np.ndarray]:
    keys = ("vol_ratio", "close_pos", "mom5", "rsi6", "ma20_dev", "atr_pct", "macd_hist")
    return {
        key: pd.DataFrame(panel.indicators[key]).rank(axis=1, pct=True).fillna(0.0).to_numpy()
        for key in keys
    }


def _score(ranks: dict[str, np.ndarray], direction: str) -> np.ndarray:
    vol, pos, mom = ranks["vol_ratio"], ranks["close_pos"], ranks["mom5"]
    rsi, trend, atr = ranks["rsi6"], ranks["ma20_dev"], ranks["atr_pct"]
    macd = ranks["macd_hist"]
    if direction == "momentum":
        return 0.35 * vol + 0.25 * pos + 0.20 * mom + 0.10 * trend + 0.10 * rsi - 0.05 * atr
    # reversal：低波动、低收盘位置、低动量、低 RSI。
    return -0.35 * vol - 0.25 * pos - 0.20 * mom - 0.10 * trend - 0.10 * rsi - 0.10 * atr + 0.05 * macd


def _eligible(panel: Panel, combo: Combo, regime: np.ndarray) -> np.ndarray:
    ind = panel.indicators
    base = (
        panel.has_bar
        & (panel.close > 0)
        & (panel.volume > 0)
        & (panel.amount >= combo.amount)
        & ind["not_limit"]
        & (ind["atr_pct"] >= 0.008)
        & (ind["atr_pct"] <= 0.10)
    )
    if combo.direction == "momentum":
        mask = (
            base
            & (ind["vol_ratio"] >= combo.vol)
            & (ind["close_pos"] >= combo.pos)
            & (ind["rsi6"] >= combo.rsi_low)
            & (ind["rsi6"] <= combo.rsi_high)
            & (ind["mom5"] >= combo.mom)
            & (ind["mom5"] <= 0.30)
            & ind["trend_a"]
        )
        if combo.macd == 1:
            mask &= ind["macd_hist"] > 0
    else:
        mask = (
            base
            & (ind["vol_ratio"] <= combo.vol)
            & (ind["close_pos"] <= combo.pos)
            & (ind["rsi6"] >= 5)
            & (ind["rsi6"] <= combo.rsi_high)
            & (ind["mom5"] >= -0.25)
            & (ind["mom5"] <= combo.mom)
        )
        if combo.macd == -1:
            mask &= ind["macd_hist"] < 0
    mask[:60, :] = False
    mask &= regime[:, None]
    return mask


def _pick(score: np.ndarray, eligible: np.ndarray, returns: np.ndarray, top_n: int) -> np.ndarray:
    masked = np.where(eligible, score, -np.inf)
    kth = min(top_n, masked.shape[1]) - 1
    top = np.argpartition(-masked, kth, axis=1)[:, :top_n]
    picks = np.zeros_like(eligible)
    np.put_along_axis(picks, top, True, axis=1)
    picks &= eligible
    count = picks.sum(axis=1)
    gross = np.where(count > 0, (returns * picks).sum(axis=1) / np.maximum(count, 1), 0.0)
    return np.where(count > 0, gross - ROUND_TRIP_COST, 0.0), picks


def _candidates(hold: int) -> list[Combo]:
    combos: list[Combo] = []
    for top_n in (1, 2, 3):
        for regime in range(7):
            for amount in (5e7, 1e8):
                for vol in (1.2, 1.5, 2.0):
                    for pos in (0.6, 0.8):
                        for rsi_high in (85.0, 90.0):
                            for mom in (0.02, 0.05):
                                for macd in (0, 1):
                                    combos.append(
                                        Combo("momentum", top_n, vol, pos, 50.0, rsi_high, mom, amount, regime, macd, hold)
                                    )
                for vol in (0.6, 0.8, 1.0):
                    for pos in (0.2, 0.35):
                        for rsi_high in (35.0, 45.0):
                            for mom in (0.0, -0.03):
                                for macd in (0, -1):
                                    combos.append(
                                        Combo("reversal", top_n, vol, pos, 5.0, rsi_high, mom, amount, regime, macd, hold)
                                    )
    return combos


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hold-days", type=int, default=1)
    parser.add_argument("--output", default=str(ROOT / "results" / "optimize_v2.json"))
    parser.add_argument("--max-combos", type=int, default=0)
    args = parser.parse_args()

    panel = load_panel()
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = _exit_returns(panel, args.hold_days)
    dates = panel.dates
    combos = _candidates(args.hold_days)
    if args.max_combos:
        combos = combos[: args.max_combos]
    print(f"股票池 {len(panel.symbols)}，组合 {len(combos)}，hold_days={args.hold_days}")

    rows: list[dict[str, Any]] = []
    for index, combo in enumerate(combos, start=1):
        score = _score(ranks, combo.direction)
        eligible = _eligible(panel, combo, regimes[combo.regime])
        daily, picks = _pick(score, eligible, returns, combo.top_n)
        daily = daily[:-max(1, args.hold_days)]
        picks = picks[:-max(1, args.hold_days)]
        train = _metrics(_slice(dates, daily, FULL_START, TRAIN_END))
        valid = _metrics(_slice(dates, daily, VALID_START, dates[-1]))
        full = _metrics(_slice(dates, daily, FULL_START, dates[-1]))
        rows.append(
            {
                "params": combo.as_dict(),
                "train": train,
                "validation": valid,
                "full": full,
                "_daily": daily,
                "_picks": picks,
            }
        )
        if index % 500 == 0:
            print(f"  已评估 {index}/{len(combos)}")

    # 先看验证期收益，再看训练期；不直接用全样本排名。
    ordered = sorted(
        rows,
        key=lambda item: (
            item["validation"].get("total_return", -9),
            item["train"].get("total_return", -9),
        ),
        reverse=True,
    )
    best = ordered[0]
    for item in rows:
        item.pop("_daily", None)
        item.pop("_picks", None)

    payload = {
        "generated_at": datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
        "hold_days": args.hold_days,
        "universe": {"symbols": len(panel.symbols), "start": str(dates[60].date()), "end": str(dates[-1].date())},
        "cost_round_trip": ROUND_TRIP_COST,
        "best": {key: value for key, value in best.items() if not key.startswith("_")},
        "top_validation": [
            {
                "params": item["params"],
                "train": item["train"],
                "validation": item["validation"],
                "full": item["full"],
            }
            for item in ordered[:30]
        ],
        "hits_50pct": [
            {
                "params": item["params"],
                "train": item["train"],
                "validation": item["validation"],
                "full": item["full"],
            }
            for item in ordered
            if item["validation"].get("total_return", -9) >= 0.5
        ],
    }
    Path(args.output).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "best": payload["best"]["params"],
                "train": payload["best"]["train"],
                "validation": payload["best"]["validation"],
                "full": payload["best"]["full"],
                "hits_50pct": len(payload["hits_50pct"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
