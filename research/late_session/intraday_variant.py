"""对照实验：同一套选股规则改为「早盘开盘买、当日收盘卖」。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from backtest import FULL_START, ROUND_TRIP_COST, load_panel
from final_backtest import RULES, _eligible, _score

ROOT = Path(__file__).resolve().parent


def main() -> None:
    panel = load_panel()
    dates = panel.dates
    start = int(np.searchsorted(dates, FULL_START))
    intraday = panel.close / panel.open_raw - 1.0
    rows: list[dict[str, float]] = []
    for rule in RULES:
        score = _score(panel, rule)
        eligible = _eligible(panel, rule)
        # 用 T-1 的指标在 T 日开盘买入，避免使用 T 日收盘后信息。
        eligible = np.vstack([np.zeros((1, eligible.shape[1]), dtype=bool), eligible[:-1]])
        score = np.vstack([np.full((1, score.shape[1]), -np.inf), score[:-1]])
        masked = np.where(eligible, score, -np.inf)
        top = np.argpartition(-masked, rule.top_n - 1, axis=1)[:, : rule.top_n]
        picks = np.zeros_like(eligible)
        np.put_along_axis(picks, top, True, axis=1)
        picks &= eligible
        count = picks.sum(axis=1)
        daily = np.where(
            count > 0,
            (np.nan_to_num(intraday) * picks).sum(axis=1) / np.maximum(count, 1) - ROUND_TRIP_COST,
            0.0,
        )
        sample = daily[start:-1]
        equity = np.cumprod(1 + sample)
        total = float(equity[-1] - 1)
        vol = float(np.std(sample, ddof=1) * np.sqrt(252))
        rows.append(
            {
                "rule": rule.key,
                "total_return": round(total, 6),
                "annual_return": round(float((1 + total) ** (252 / len(sample)) - 1), 6),
                "sharpe": round(float((sample.mean() * 252 - 0.02) / vol) if vol else 0.0, 3),
                "max_drawdown": round(float((equity / np.maximum.accumulate(equity) - 1).min()), 6),
                "trade_days": int((count[start:-1] > 0).sum()),
            }
        )
    frame = pd.DataFrame(rows)
    print(frame.to_string(index=False))
    (ROOT / "results" / "intraday_variant.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
