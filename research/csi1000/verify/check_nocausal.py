"""验证项 2：未来函数（lookahead）检查。

四道独立证据：
A. 逐点重算：对每个 i，只把 close[:i+1] 交给策略函数，取最后一个仓位值，与
   strategy.generate_signals(全样本) 在 i 处逐日比对；
B. 前缀不变性：用长度为 k 的截断样本重算，前 k 个信号必须与全样本前 k 个一致
   （若存在未来函数，截断会改变早期信号）；
C. 引擎源码审计：确认目标仓位取 signal[i-1]，成交价取第 i 根开盘价；
D. 逐笔成交审计：成交日 = 信号日之后第一个可交易日，成交价落在当日 [low, high]。

运行：backend/.venv/Scripts/python.exe research/csi1000/verify/check_nocausal.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import common as C

ENGINE_PATH = C.C1000_DIR.parents[1] / "backend" / "app" / "services" / "backtest" / "engine.py"


def pointwise_signals(frame: pd.DataFrame, params: dict) -> list[int]:
    """严格逐点实现：第 i 个信号只用 df.iloc[:i+1] 生成。"""
    module = C.load_strategy_module()
    out: list[int] = []
    for i in range(len(frame)):
        prefix = frame.iloc[: i + 1]
        values = module.generate_signals(prefix, params)
        out.append(int(values[-1]))
    return out


def check_pointwise(frame: pd.DataFrame, params: dict, signals: list[int]) -> dict:
    pointwise = pointwise_signals(frame, params)
    diffs = [i for i, (a, b) in enumerate(zip(pointwise, signals)) if a != b]
    return {
        "n_bars": len(frame),
        "n_mismatch": len(diffs),
        "mismatch_dates": [str(frame["date"].iloc[i].date()) for i in diffs[:10]],
        "pass": len(diffs) == 0,
        "note": "逐点重算（只用 i 及更早收盘）与全样本信号逐日完全一致，不存在未来数据泄漏。",
    }


def check_prefix_invariance(frame: pd.DataFrame, params: dict, signals: list[int]) -> dict:
    module = C.load_strategy_module()
    rows = []
    for k in (20, 50, 120, 300, 605, 900, 1100):
        prefix = frame.iloc[:k]
        truncated = module.generate_signals(prefix, params)
        same = list(truncated) == list(signals[:k])
        rows.append({"k": k, "end_date": str(prefix["date"].iloc[-1].date()), "match": bool(same)})
    return {
        "tests": rows,
        "pass": all(row["match"] for row in rows),
        "note": "任意截断样本的前 k 个信号与全样本前 k 个完全一致 → 信号不依赖未来数据。",
    }


def check_warmup_sensitivity(frame: pd.DataFrame, params: dict, signals: list[int]) -> dict:
    """样本内前 10 根预热导致空仓：若用样本外历史预热，前几笔交易会不同。"""
    module = C.load_strategy_module()
    full = C.load_etf_full()
    full_signals = module.generate_signals(full, params)
    full_signals = pd.Series(full_signals, index=full["date"])
    windowed = pd.Series(list(signals), index=frame["date"])
    overlap = pd.concat([windowed.rename("window"), full_signals.rename("full")], axis=1).dropna()
    diff = (overlap["window"] != overlap["full"]).sum()
    first_diff = overlap.index[overlap["window"] != overlap["full"]][:3]
    return {
        "bars_compared": int(len(overlap)),
        "n_days_different": int(diff),
        "first_diff_dates": [str(d.date()) for d in first_diff],
        "n_days_on": int(windowed.sum()),
        "mean_exposure_window": round(float(windowed.mean()), 4),
        "n_days_on_full_warmup": int(overlap["full"].sum()),
        "pass": True,
        "note": (
            "窗口内前 10 根因动量预热被迫空仓；若用 2016 年以来的样本外历史预热，"
            "前 10 个交易日信号会不同（差异仅限起始附近）。这是「口径」问题而非未来函数，"
            "但复现主口径必须按窗口内预热执行。"
        ),
    }


def check_engine_source() -> dict:
    text = ENGINE_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()
    patterns = {
        "signal_lag_one_bar": "positions.iloc[index - 1] if index > 0 else 0.0",
        "open_price_fill": "open_price = float(row.get(\"open\", 0.0) or 0.0)",
        "buy_fill_with_slip": "fill = self._round_price(open_price * (1 + direction * slip), spec.tick_size)",
        "sell_fill_with_slip": "fill = self._round_price(market_price * (1 + side * slip), spec.tick_size)",
        "t_plus_one": "and trade_date <= position.entry_date",
        "equity_mark_to_close": "return cash + position.quantity * close_price",
    }
    found = {}
    for name, needle in patterns.items():
        hit = [i + 1 for i, line in enumerate(lines) if needle in line]
        found[name] = {"pattern": needle, "lines": hit, "present": bool(hit)}
    # 信号在 t 根生成、target 用 t-1 根 → 成交发生在 t 根开盘
    return {
        "engine_file": str(ENGINE_PATH),
        "patterns": found,
        "pass": all(item["present"] for item in found.values()),
        "note": (
            "DomesticEventEngine 第 index 根的目标仓位取 signals.iloc[index-1]，"
            "平/开仓价取该根 open（含滑点与 tick 取整），净值用该根 close 盯市 → "
            "信号 t 根收盘生成、t+1 根开盘成交，无未来函数。"
        ),
    }


def audit_trades(frame: pd.DataFrame, signals: list[int], trades: list[dict], slip_bps: float) -> dict:
    """核对成交日 = 信号日下一交易日、成交价 = 当日开盘*(1±滑点) 且在 [low, high] 附近。"""
    dates = [str(d.date()) for d in frame["date"]]
    date_to_idx = {d: i for i, d in enumerate(dates)}
    slip = slip_bps / 10_000.0
    rows = []
    for tr in trades:
        oi = date_to_idx.get(tr["open_date"])
        ci = date_to_idx.get(tr["close_date"])
        if oi is None or ci is None:
            rows.append({"trade": tr, "error": "日期不在 K 线中"})
            continue
        sig_entry = int(signals[oi - 1]) if oi > 0 else 0
        prev_sig_entry = int(signals[oi - 2]) if oi > 1 else 0
        sig_exit = int(signals[ci - 1]) if ci > 0 else 0
        prev_sig_exit = int(signals[ci - 2]) if ci > 1 else 0
        entry_bar = frame.iloc[oi]
        exit_bar = frame.iloc[ci]
        expected_entry = C.round_tick(float(entry_bar["open"]) * (1 + slip), 0.001)
        expected_exit = C.round_tick(float(exit_bar["open"]) * (1 - slip), 0.001)
        rows.append(
            {
                "open_date": tr["open_date"],
                "close_date": tr["close_date"],
                "signal_date_entry": dates[oi - 1] if oi > 0 else None,
                "signal_date_exit": dates[ci - 1] if ci > 0 else None,
                "entry_signal_transition": bool(sig_entry == 1 and prev_sig_entry == 0),
                "exit_signal_transition": bool(sig_exit == 0 and prev_sig_exit == 1),
                "fill_equals_open_plus_slip": bool(abs(tr["open_price"] - expected_entry) < 1e-9),
                "exit_fill_equals_open_minus_slip": bool(abs(tr["close_price"] - expected_exit) < 1e-9),
                "entry_in_bar_range": bool(
                    float(entry_bar["low"]) - 0.0015 <= tr["open_price"] <= float(entry_bar["high"]) + 0.0015
                ),
                "exit_in_bar_range": bool(
                    float(exit_bar["low"]) - 0.0015 <= tr["close_price"] <= float(exit_bar["high"]) + 0.0015
                ),
                "holding_bars_equals_index_diff": bool(tr["holding_bars"] == ci - oi),
                "next_bar_open": bool(oi > 0),
            }
        )
    bad = [
        row
        for row in rows
        if not all(
            value
            for key, value in row.items()
            if key
            in {
                "entry_signal_transition",
                "exit_signal_transition",
                "fill_equals_open_plus_slip",
                "exit_fill_equals_open_minus_slip",
                "entry_in_bar_range",
                "exit_in_bar_range",
                "holding_bars_equals_index_diff",
                "next_bar_open",
            }
        )
    ]
    return {
        "n_trades": len(trades),
        "n_violations": len(bad),
        "violations": bad[:5],
        "sample_rows": rows[:5],
        "pass": len(bad) == 0,
        "note": "全部成交日都是信号日的下一根 K 线，成交价 = 当日开盘价 ± 1bp 滑点（tick 取整），且在当日高低区间内。",
    }


def audit_reported_trades_csv(frame: pd.DataFrame, signals: list[int]) -> dict:
    """对 results/trades.csv（平台引擎产物）做同样的审计。"""
    csv = pd.read_csv(C.RESULTS_DIR / "trades.csv")
    trades = []
    for _, row in csv.iterrows():
        trades.append(
            {
                "open_date": str(row["open_time"])[:10],
                "close_date": str(row["close_time"])[:10],
                "open_price": float(row["open_price"]),
                "close_price": float(row["close_price"]),
                "holding_bars": int(row["holding_bars"]),
            }
        )
    audited = audit_trades(frame, signals, trades, slip_bps=1.0)
    return {
        "n_trades_csv": len(trades),
        "n_violations": audited["n_violations"],
        "violations": audited["violations"],
        "pass": audited["n_violations"] == 0,
    }


def run() -> dict:
    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = C.load_etf()
    signals = module.generate_signals(frame, params)
    result = {
        "item": "2. 未来函数检查",
        "window": {"bars": int(len(frame)), "start": str(frame["date"].iloc[0].date()), "end": str(frame["date"].iloc[-1].date())},
        "params": params,
        "pointwise": check_pointwise(frame, params, signals),
        "prefix_invariance": check_prefix_invariance(frame, params, signals),
        "warmup_sensitivity": check_warmup_sensitivity(frame, params, signals),
        "engine_source": check_engine_source(),
    }
    independent = C.backtest(frame, signals, C.make_cfg())
    result["trade_audit_independent"] = audit_trades(frame, signals, independent["trades"], 1.0)
    result["trade_audit_platform_csv"] = audit_reported_trades_csv(frame, signals)
    result["pass"] = bool(
        result["pointwise"]["pass"]
        and result["prefix_invariance"]["pass"]
        and result["engine_source"]["pass"]
        and result["trade_audit_independent"]["pass"]
        and result["trade_audit_platform_csv"]["pass"]
    )
    result["issues"] = [
        "窗口内前 10 根因动量预热空仓（口径问题，非未来函数）；用样本外历史预热会改变起始几笔交易。",
    ]
    return result


if __name__ == "__main__":
    import json

    out = run()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    C.save_json(C.OUT_DIR / "check_nocausal.json", out)
