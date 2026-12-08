"""为仿真挑选流动性候选池，并复核缩小股票池后的策略表现。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from backtest import load_panel
from robustness import BASE, simulate

ROOT = Path(__file__).resolve().parent
BASE = replace(
    BASE,
    top_n=2,
    vol=1.5,
    pos=0.7,
    rsi_high=90.0,
    mom=0.05,
    amount=1e8,
    regime=1,
    macd=1,
    hold=3,
)


def subset(panel, symbols: list[str]):
    cols = [panel.symbols.index(symbol) for symbol in symbols if symbol in panel.symbols]
    return type(panel)(
        dates=panel.dates,
        symbols=[panel.symbols[col] for col in cols],
        names={panel.symbols[col]: panel.names[panel.symbols[col]] for col in cols},
        has_bar=panel.has_bar[:, cols],
        close=panel.close[:, cols],
        open_raw=panel.open_raw[:, cols],
        high=panel.high[:, cols],
        low=panel.low[:, cols],
        volume=panel.volume[:, cols],
        amount=panel.amount[:, cols],
        limit_pct=panel.limit_pct[:, cols],
        indicators={key: value[:, cols] for key, value in panel.indicators.items()},
        trade_return=panel.trade_return[:, cols],
        benchmark_ok=panel.benchmark_ok,
        excluded_st=panel.excluded_st,
    )


def main() -> None:
    panel = load_panel()
    recent = panel.amount[-250:]
    liquidity = pd.Series(np.nanmedian(recent, axis=0), index=panel.symbols).sort_values(ascending=False)
    for size in (50, 80, 120, 200, len(panel.symbols)):
        symbols = list(liquidity.head(size).index)
        result = simulate(subset(panel, symbols), BASE, 0)
        payload = {
            "size": size,
            "symbols": symbols,
            "metrics": {key: result[key] for key in ("trades", "total_return", "max_drawdown", "sharpe", "train_return", "validation_return")},
        }
        (ROOT / "results" / f"simulation_universe_{size}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(size, payload["metrics"])


if __name__ == "__main__":
    main()
