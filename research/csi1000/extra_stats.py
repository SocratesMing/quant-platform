"""补充统计：替代窗口、前后半段、逐笔交易分布、月度胜率。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import load_etf, make_config, run_backtest  # noqa: E402

RESULTS = HERE / "results"


def load_module():
    spec = importlib.util.spec_from_file_location("csi1000_strategy", HERE / "strategy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def params(module):
    return {item["name"]: item["default"] for item in module.PARAMS}


def window_metrics(frame, module, config, start, end):
    part = frame[(frame["date"] >= start) & (frame["date"] <= end)].reset_index(drop=True)
    signals = module.generate_signals(part, params(module))
    result = run_backtest(part, signals, config)
    m = result["metrics"]
    return {
        "window": f"{start} ~ {end}",
        "bars": len(part),
        "total_return": m["total_return"],
        "annual_return": m["annual_return"],
        "max_drawdown": m["max_drawdown"],
        "sharpe": m["sharpe_ratio"],
        "trades": m["trade_count"],
        "exposure": float(result["curve"]["position"].mean()),
    }


def main() -> None:
    module = load_module()
    config = make_config()
    etf = load_etf()
    full = pd.read_csv(HERE / "data" / "csi1000_etf_512100_qfq.csv", parse_dates=["date"])
    full["time"] = full["date"].dt.strftime("%Y-%m-%dT00:00")
    full["open_interest"] = 0.0

    windows = [
        ("2019-10-28", "2024-10-28"),
        ("2020-10-28", "2025-10-28"),
        ("2021-04-28", "2026-04-28"),
        ("2021-10-28", "2026-10-27"),
        ("2022-10-28", "2026-10-27"),
    ]
    rows = [window_metrics(full, module, config, start, end) for start, end in windows]
    windows_df = pd.DataFrame(rows)

    # 前后半段
    halves = [
        ("2021-10-28", "2024-04-30"),
        ("2024-05-01", "2026-10-27"),
    ]
    half_rows = [window_metrics(etf, module, config, start, end) for start, end in halves]

    # 主样本逐笔与月度
    result = run_backtest(etf, module.generate_signals(etf, params(module)), config)
    trades = pd.DataFrame(result["trades"])
    curve = result["curve"].copy()
    curve["date"] = pd.to_datetime(curve["date"])
    monthly = curve.set_index("date")["equity"].resample("ME").last().pct_change().dropna()

    trade_stats = {
        "trade_count": int(len(trades)),
        "win_rate": float((trades["pnl"] > 0).mean()),
        "avg_win": float(trades.loc[trades["pnl"] > 0, "pnl"].mean()),
        "avg_loss": float(trades.loc[trades["pnl"] < 0, "pnl"].mean()),
        "best_trade_return": float(trades["return_pct"].max()),
        "worst_trade_return": float(trades["return_pct"].min()),
        "avg_holding_bars": float(trades["holding_bars"].mean()),
        "median_holding_bars": float(trades["holding_bars"].median()),
    }
    monthly_stats = {
        "months": int(len(monthly)),
        "positive_months": int((monthly > 0).sum()),
        "monthly_win_rate": float((monthly > 0).mean()),
        "best_month": float(monthly.max()),
        "worst_month": float(monthly.min()),
    }

    windows_df.to_csv(RESULTS / "windows.csv", index=False, encoding="utf-8-sig")
    payload = {
        "alternative_windows": windows_df.to_dict("records"),
        "halves": half_rows,
        "trade_stats": trade_stats,
        "monthly_stats": monthly_stats,
    }
    (RESULTS / "extra_stats.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", lambda x: f"{x:+.4f}")
    print("替代窗口：")
    print(windows_df.to_string(index=False))
    print("\n前后半段：")
    print(pd.DataFrame(half_rows).to_string(index=False))
    print("\n逐笔统计：", json.dumps(trade_stats, ensure_ascii=False, indent=2))
    print("月度统计：", json.dumps(monthly_stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
