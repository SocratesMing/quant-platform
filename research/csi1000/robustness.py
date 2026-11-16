"""动量择时族的参数平原、成本敏感性与替代窗口检验。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import load_etf, load_index, make_config, run_backtest  # noqa: E402

BASE = make_config()


def signals_mom(frame: pd.DataFrame, lookback: int, buffer: float = 0.0, smooth: int = 1) -> pd.Series:
    mom = frame["close"].pct_change(lookback)
    if smooth > 1:
        mom = mom.rolling(smooth, min_periods=1).mean()
    return (mom > buffer).astype(float).fillna(0.0)


def signals_mom_filter(frame: pd.DataFrame, lookback: int, ma: int) -> pd.Series:
    close = frame["close"]
    mom = close.pct_change(lookback)
    trend = close > close.rolling(ma, min_periods=ma).mean()
    return ((mom > 0) & trend).astype(float).fillna(0.0)


def metrics_of(frame: pd.DataFrame, signals: pd.Series, config=None) -> dict:
    m = run_backtest(frame, signals, config or BASE)["metrics"]
    return {
        "annual": m["annual_return"],
        "total": m["total_return"],
        "mdd": m["max_drawdown"],
        "sharpe": m["sharpe_ratio"],
        "trades": m["trade_count"],
        "exposure": None,
    }


def run_table(frame: pd.DataFrame, config=None) -> pd.DataFrame:
    rows = []
    for lb in (3, 5, 8, 10, 12, 15, 20, 25, 30, 40, 60):
        r = metrics_of(frame, signals_mom(frame, lb), config)
        r["variant"] = f"MOM{lb}"
        rows.append(r)
    for lb in (5, 10, 15, 20):
        for buf in (0.005, 0.01, 0.02):
            r = metrics_of(frame, signals_mom(frame, lb, buf), config)
            r["variant"] = f"MOM{lb}+buf{buf:.3f}"
            rows.append(r)
    for lb in (5, 10, 15, 20):
        for ma in (20, 60, 120, 200):
            r = metrics_of(frame, signals_mom_filter(frame, lb, ma), config)
            r["variant"] = f"MOM{lb}&MA{ma}"
            rows.append(r)
    for sm in (2, 3, 5):
        r = metrics_of(frame, signals_mom(frame, 10, 0.0, sm), config)
        r["variant"] = f"MOM10 smooth{sm}"
        rows.append(r)
    return pd.DataFrame(rows).sort_values("annual", ascending=False)


def main() -> None:
    etf = load_etf()
    index = load_index()
    etf_config = BASE
    index_config = make_config(symbol="000852", lot_size=1, tick_size=0.01, initial_capital=10_000_000.0)

    print("=== ETF 参数平原 ===")
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", lambda x: f"{x:+.3f}")
    print(run_table(etf).to_string(index=False))

    print("\n=== 指数(000852) 同信号验证 ===")
    print(run_table(index, index_config).head(15).to_string(index=False))

    print("\n=== 替代历史窗口（ETF，MOM 各参数） ===")
    full = pd.read_csv(
        Path(__file__).resolve().parent / "data" / "csi1000_etf_512100_qfq.csv", parse_dates=["date"]
    )
    full["time"] = full["date"].dt.strftime("%Y-%m-%dT00:00")
    full["open_interest"] = 0.0
    windows = [
        ("2019-10-28", "2024-10-28"),
        ("2020-10-28", "2025-10-28"),
        ("2021-04-28", "2026-04-28"),
        ("2021-10-28", "2026-10-27"),
        ("2022-10-28", "2026-10-27"),
    ]
    rows = []
    for start, end in windows:
        part = full[(full["date"] >= start) & (full["date"] <= end)].reset_index(drop=True)
        for lb in (5, 10, 15, 20):
            r = metrics_of(part, signals_mom(part, lb))
            rows.append({"window": f"{start[:7]}~{end[:7]}", "variant": f"MOM{lb}", **r})
        bh = metrics_of(part, pd.Series(1.0, index=part.index))
        rows.append({"window": f"{start[:7]}~{end[:7]}", "variant": "B&H", **bh})
    table = pd.DataFrame(rows)
    print(table.pivot(index="window", columns="variant", values="annual").to_string())

    print("\n=== 成本敏感性（MOM10 / ETF） ===")
    for rates in [
        {"commission_rate": 0.0003, "slippage_bps": 1.0},
        {"commission_rate": 0.0005, "slippage_bps": 2.0},
        {"commission_rate": 0.0008, "slippage_bps": 3.0},
        {"commission_rate": 0.0010, "slippage_bps": 5.0},
    ]:
        config = make_config(**rates)
        r = run_backtest(etf, signals_mom(etf, 10), config)["metrics"]
        print(
            f"费率 {rates['commission_rate']:.4f} 滑点 {rates['slippage_bps']:.1f}bp → "
            f"年化 {r['annual_return']:+.2%} 回撤 {r['max_drawdown']:.2%} "
            f"Sharpe {r['sharpe_ratio']:.2f} 交易 {r['trade_count']}"
        )


if __name__ == "__main__":
    main()
