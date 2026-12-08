"""扫描尾盘量价指标与次日开盘收益的关系，为策略规则提供依据。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from backtest import FULL_START, ROUND_TRIP_COST, load_panel

ROOT = Path(__file__).resolve().parent
FACTORS = ["vol_ratio", "close_pos", "mom5", "rsi6", "ma20_dev", "macd_hist", "atr_pct"]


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
        & (ind["rsi6"] > 0)
        & (ind["atr_pct"] > 0)
    )

    rows: list[dict[str, float]] = []
    for factor in FACTORS:
        value = ind[factor]
        frame = pd.DataFrame(np.where(base, value, np.nan))
        ranks = frame.rank(axis=1, pct=True).to_numpy()
        for lower, upper, label in (
            (0.0, 0.2, "Q1"),
            (0.2, 0.4, "Q2"),
            (0.4, 0.6, "Q3"),
            (0.6, 0.8, "Q4"),
            (0.8, 1.01, "Q5"),
        ):
            mask = base & (ranks >= lower) & (ranks < upper)
            values = ret[mask]
            if len(values) < 100:
                continue
            rows.append(
                {
                    "factor": factor,
                    "bucket": label,
                    "samples": int(len(values)),
                    "gross_mean_bp": round(float(values.mean()) * 1e4, 2),
                    "net_mean_bp": round(float(values.mean() - ROUND_TRIP_COST) * 1e4, 2),
                    "win_rate": round(float((values > ROUND_TRIP_COST).mean()), 4),
                    "t_stat": round(float(values.mean() / (values.std(ddof=1) / np.sqrt(len(values)))), 2),
                }
            )

    # 两个关键条件的联合分组：收盘位置 × 量比。
    pos = pd.DataFrame(np.where(base, ind["close_pos"], np.nan)).rank(axis=1, pct=True).to_numpy()
    vol = pd.DataFrame(np.where(base, ind["vol_ratio"], np.nan)).rank(axis=1, pct=True).to_numpy()
    for pos_label, pos_mask in (("低收盘位置", pos < 0.4), ("高收盘位置", pos > 0.6)):
        for vol_label, vol_mask in (("低量比", vol < 0.5), ("高量比", vol > 0.8)):
            mask = base & pos_mask & vol_mask
            values = ret[mask]
            if len(values) < 100:
                continue
            rows.append(
                {
                    "factor": f"{pos_label}+{vol_label}",
                    "bucket": "joint",
                    "samples": int(len(values)),
                    "gross_mean_bp": round(float(values.mean()) * 1e4, 2),
                    "net_mean_bp": round(float(values.mean() - ROUND_TRIP_COST) * 1e4, 2),
                    "win_rate": round(float((values > ROUND_TRIP_COST).mean()), 4),
                    "t_stat": round(float(values.mean() / (values.std(ddof=1) / np.sqrt(len(values)))), 2),
                }
            )

    result = pd.DataFrame(rows)
    out = ROOT / "results" / "factor_scan.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(out, index=False, encoding="utf-8-sig")
    print(result.to_string(index=False))
    print(f"\n保存到 {out}")
    (ROOT / "results" / "factor_scan.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
