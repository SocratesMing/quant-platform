"""粗粒度组合扫描：检查是否存在“尾盘条件 → 次日开盘”正收益子集。

仅用于判断策略可行性，不做实盘参数选择。训练期找条件，验证期复核。
"""

from __future__ import annotations

from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from backtest import FULL_START, TRAIN_END, VALID_START, load_panel

ROOT = Path(__file__).resolve().parent
FACTORS = ["vol_ratio", "close_pos", "mom5", "rsi6", "ma20_dev", "atr_pct"]
LABELS = ("低", "中", "高")


def main() -> None:
    panel = load_panel()
    dates = panel.dates
    start = int(np.searchsorted(dates, FULL_START))
    ret = panel.trade_return[start:-1]
    ind = {key: value[start:-1] for key, value in panel.indicators.items()}
    trade_dates = dates[start:-1]
    base = (
        panel.has_bar[start:-1]
        & (panel.close[start:-1] > 0)
        & (panel.volume[start:-1] > 0)
        & (panel.amount[start:-1] >= 5e7)
        & ind["not_limit"]
    )
    buckets: dict[str, np.ndarray] = {}
    for factor in FACTORS:
        rank = pd.DataFrame(np.where(base, ind[factor], np.nan)).rank(axis=1, pct=True).to_numpy()
        buckets[factor] = np.where(rank < 1 / 3, 0, np.where(rank < 2 / 3, 1, 2))

    train_mask = (trade_dates >= FULL_START) & (trade_dates <= TRAIN_END)
    valid_mask = trade_dates >= VALID_START
    rows: list[dict[str, object]] = []
    for combo in product((0, 1, 2), repeat=len(FACTORS)):
        mask = base.copy()
        for factor, bucket in zip(FACTORS, combo, strict=False):
            mask &= buckets[factor] == bucket
        train_values = ret[mask & train_mask[:, None]]
        valid_values = ret[mask & valid_mask[:, None]]
        if len(train_values) < 300 or len(valid_values) < 150:
            continue
        train_mean = float(train_values.mean()) * 1e4
        valid_mean = float(valid_values.mean()) * 1e4
        rows.append(
            {
                "combo": "+".join(f"{f}={LABELS[b]}" for f, b in zip(FACTORS, combo, strict=False)),
                "train_n": int(len(train_values)),
                "train_bp": round(train_mean, 2),
                "train_t": round(float(train_values.mean() / (train_values.std(ddof=1) / np.sqrt(len(train_values)))), 2),
                "valid_n": int(len(valid_values)),
                "valid_bp": round(valid_mean, 2),
                "valid_t": round(float(valid_values.mean() / (valid_values.std(ddof=1) / np.sqrt(len(valid_values)))), 2),
            }
        )

    frame = pd.DataFrame(rows).sort_values("train_bp", ascending=False)
    frame.to_csv(ROOT / "results" / "combo_scan.csv", index=False, encoding="utf-8-sig")
    print("训练集均值最高的 20 个组合：")
    print(frame.head(20).to_string(index=False))
    print("\n训练与验证同时为正的组合：")
    both = frame[(frame["train_bp"] > 0) & (frame["valid_bp"] > 0)]
    print(both.to_string(index=False) if len(both) else "无")
    print(f"\n共 {len(frame)} 个组合，保存到 results/combo_scan.csv")


if __name__ == "__main__":
    main()
