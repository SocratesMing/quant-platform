"""验证项 3：独立复算（不 import harness）。

用 verify/common.py 里从零实现的 pandas/numpy 事件驱动回测，按同样口径
（t+1 开盘成交、佣金 0.03%+最低 5 元、1bp 滑点、ETF 免印花税、95% 仓位、
100 股整手、T+1）重算，并与主口径 metrics.json 对照。
同时 import harness 再跑一次平台引擎，确认主口径可复现；并做逐日净值比对。

运行：backend/.venv/Scripts/python.exe research/csi1000/verify/check_independent.py
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

import common as C


def main_baseline_from_harness() -> dict:
    """仅为对照：用 Lead 的 harness 复跑一次平台引擎。"""
    import sys

    sys.path.insert(0, str(C.C1000_DIR.parents[1]))  # 仓库根
    sys.path.insert(0, str(C.C1000_DIR))
    from harness import load_etf, make_config, run_backtest  # noqa: PLC0415

    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = load_etf()
    signals = module.generate_signals(frame, params)
    config = make_config(symbol="512100", name="中证1000十日动量择时(512100)")
    result = run_backtest(frame, signals, config)
    return {"metrics": result["metrics"], "curve": result["curve"], "trades": result["trades"], "logs": result["logs"]}


def compare_independent() -> dict:
    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = C.load_etf()
    signals = module.generate_signals(frame, params)

    indie = C.backtest(frame, signals, C.make_cfg())
    harness = main_baseline_from_harness()
    reported = json.loads((C.RESULTS_DIR / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    store = pd.read_csv(C.RESULTS_DIR / "equity_curve.csv")

    keys = ["total_return", "annual_return", "max_drawdown", "sharpe_ratio", "trade_count", "win_rate", "total_commission"]
    rows = []
    for key in keys:
        rows.append(
            {
                "metric": key,
                "reported_json": reported[key],
                "harness_rerun": harness["metrics"][key],
                "independent": indie["metrics"][key],
                "indie_vs_reported": round(
                    float(indie["metrics"][key]) - float(reported[key]), 6
                )
                if isinstance(reported[key], (int, float))
                else None,
            }
        )

    # 逐日净值比对（独立 vs 平台引擎复跑；独立 vs 已落盘 equity_curve.csv）
    curve = harness["curve"].copy()
    curve["date"] = pd.to_datetime(curve["date"])
    indie_curve = pd.DataFrame({"date": pd.to_datetime(indie["dates"]), "equity_indie": indie["equity"]})
    merged = curve.merge(indie_curve, on="date", how="left")
    rel_dev = (merged["equity_indie"] - merged["equity"]) / merged["equity"]
    store_curve = store.copy()
    store_curve["date"] = pd.to_datetime(store_curve["date"])
    merged_store = store_curve.merge(indie_curve, on="date", how="left")
    rel_dev_store = (merged_store["equity_indie"] - merged_store["equity"]) / merged_store["equity"]

    diff_annual_pp = abs(float(indie["metrics"]["annual_return"]) - float(reported["annual_return"])) * 100
    diff_mdd_pp = abs(float(indie["metrics"]["max_drawdown"]) - float(reported["max_drawdown"])) * 100
    return {
        "comparison_table": rows,
        "reproducibility": {
            "harness_rerun_equals_reported": bool(
                abs(harness["metrics"]["annual_return"] - reported["annual_return"]) < 1e-6
                and harness["metrics"]["trade_count"] == reported["trade_count"]
            ),
            "harness_rerun_annual": harness["metrics"]["annual_return"],
            "harness_rerun_trades": harness["metrics"]["trade_count"],
        },
        "equity_curve_consistency": {
            "vs_harness_rerun_max_rel_dev": float(np.nanmax(np.abs(rel_dev))),
            "vs_harness_rerun_mean_rel_dev": float(np.nanmean(np.abs(rel_dev))),
            "vs_results_csv_max_rel_dev": float(np.nanmax(np.abs(rel_dev_store))),
            "n_bars_compared": int(len(merged)),
        },
        "annual_return_diff_pp": round(diff_annual_pp, 4),
        "max_drawdown_diff_pp": round(diff_mdd_pp, 4),
        "trade_count_diff": int(indie["metrics"]["trade_count"]) - int(reported["trade_count"]),
        "pass": bool(diff_annual_pp < 0.3 and diff_mdd_pp < 0.3),
        "note": (
            "独立实现与主口径（平台引擎）年化/回撤差 <0.3pp 视为通过；"
            "差异来源：整手取整、最低佣金、滑点 tick 量化（1bp 在 2.9 元价位会被 0.001 tick 吃掉）。"
        ),
    }


def scoreboard_sensitivity() -> dict:
    """独立实现的几个口径变体，说明滑点/整手/最低佣金各自影响多大。"""
    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = C.load_etf()
    signals = module.generate_signals(frame, params)
    variants = {
        "baseline(1bp,lot100,min5)": C.make_cfg(),
        "no_slippage": C.make_cfg(slippage_bps=0.0),
        "no_min_commission": C.make_cfg(min_commission=0.0),
        "fractional_lot(1)": C.make_cfg(lot_size=1),
        "zero_cost": C.make_cfg(commission_rate=0.0, min_commission=0.0, slippage_bps=0.0),
    }
    rows = []
    for name, cfg in variants.items():
        metrics = C.backtest(frame, signals, cfg)["metrics"]
        rows.append(
            {
                "variant": name,
                "annual_return": metrics["annual_return"],
                "max_drawdown": metrics["max_drawdown"],
                "trade_count": metrics["trade_count"],
                "total_commission": metrics["total_commission"],
            }
        )
    return {
        "variants": rows,
        "note": "零成本口径年化仅比主口径高约 1pp 量级 → 结论不是费用口径造成的。",
    }


def run() -> dict:
    result = {
        "item": "3. 独立复算",
        "independent_vs_main": compare_independent(),
        "cost_attribution": scoreboard_sensitivity(),
    }
    result["pass"] = result["independent_vs_main"]["pass"]
    result["issues"] = []
    return result


if __name__ == "__main__":
    out = run()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    C.save_json(C.OUT_DIR / "check_independent.json", out)
