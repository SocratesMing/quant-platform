"""最终策略候选细节：入场/离场阈值滞回、确认天数、稳健性。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import load_etf, load_index, make_config, run_backtest  # noqa: E402

ETF_CONFIG = make_config()
INDEX_CONFIG = make_config(symbol="000852", lot_size=1, tick_size=0.01, initial_capital=10_000_000.0)


def sig_hysteresis(frame: pd.DataFrame, lookback: int, entry: float, exit_: float, confirm: int = 1) -> pd.Series:
    mom = frame["close"].pct_change(lookback)
    if confirm > 1:
        mom = mom.rolling(confirm, min_periods=confirm).mean()
    positions = []
    position = 0
    for value in mom:
        if value != value:
            positions.append(0)
            continue
        if position == 0 and value > entry:
            position = 1
        elif position == 1 and value < exit_:
            position = 0
        positions.append(position)
    return pd.Series(positions, index=frame.index, dtype=float)


def row(label: str, frame: pd.DataFrame, signals: pd.Series, config) -> dict:
    result = run_backtest(frame, signals, config)
    m = result["metrics"]
    return {
        "label": label,
        "annual": m["annual_return"],
        "total": m["total_return"],
        "mdd": m["max_drawdown"],
        "sharpe": m["sharpe_ratio"],
        "calmar": m["calmar_ratio"],
        "trades": m["trade_count"],
        "win": m["win_rate"],
        "exposure": result["curve"]["position"].mean(),
    }


def main() -> None:
    etf = load_etf()
    index = load_index()
    rows = []
    for entry, exit_ in [
        (0.0, 0.0),
        (0.01, 0.0),
        (0.01, -0.01),
        (0.02, 0.0),
        (0.02, 0.01),
        (0.015, 0.0),
        (0.03, 0.0),
        (0.01, 0.005),
    ]:
        rows.append(row(f"entry={entry:.3f},exit={exit_:.3f}", etf, sig_hysteresis(etf, 10, entry, exit_), ETF_CONFIG))
    for confirm in (1, 2, 3):
        rows.append(
            row(f"entry=0.01,exit=0,confirm={confirm}", etf, sig_hysteresis(etf, 10, 0.01, 0.0, confirm), ETF_CONFIG)
        )
    table = pd.DataFrame(rows)
    pd.set_option("display.width", 220)
    pd.set_option("display.float_format", lambda x: f"{x:+.3f}")
    print("=== 滞后阈值 / 确认天数（ETF 五年） ===")
    print(table.to_string(index=False))

    print("\n=== 同一信号在指数上的表现 ===")
    idx_rows = []
    for entry, exit_ in [(0.01, 0.0), (0.01, -0.01), (0.02, 0.0)]:
        idx_rows.append(row(f"entry={entry:.3f},exit={exit_:.3f}", index, sig_hysteresis(index, 10, entry, exit_), INDEX_CONFIG))
    print(pd.DataFrame(idx_rows).to_string(index=False))


if __name__ == "__main__":
    main()
