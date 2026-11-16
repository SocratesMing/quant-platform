"""v2 审计 2：独立 walk-forward（自建折、自建候选、自建撮合，不复用 v2 研究脚本）。

- 折：train 504 / test 126 / step 126，窗口 2021-10-28 起 1210 根；
- 每折仅用训练窗指标选候选（train Sharpe，要求 train 交易 >= 4），再应用到紧邻测试窗；
- 训练指标由「全窗一次回测 + 区间收益切片」得到（信号严格因果，切片只用训练窗内收益）；
- OOS 三种口径：
    A continuous：把各折选中变体的信号拼接后，在 OOS 区间连续回测（无强制平仓，最接近实盘）；
    B per_fold_reset：逐折重置资金、各自回测后串联（v2 报告很可能采用这种方式），用于对照；
- 同口径 v1 基准；主口径/保守口径两套成本。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    OUT, START, END, RISK_FREE, candidate_specs, causal_features, compound_returns,
    fast_backtest, load_features, make_folds, momentum_state, summarize, window,
)

RESULTS = OUT / "independent_wf.json"

COST_SETS = {
    "base": dict(commission_rate=0.0003, min_commission=5.0, slippage_bps=1.0, stamp_duty=0.0),
    "conservative": dict(commission_rate=0.0005, min_commission=5.0, slippage_bps=2.0, stamp_duty=0.0005),
}


def build_signals(feat: pd.DataFrame, specs: list[dict]) -> dict[str, np.ndarray]:
    signals = {}
    for spec in specs:
        sig = np.asarray(spec["build"](feat), dtype=float)
        signals[spec["name"]] = np.nan_to_num(sig, nan=0.0)
    return signals


def _round_tick(price: float, tick: float = 0.001) -> float:
    return round(np.floor(price / tick + 0.5) * tick, 8)


def _simulate(frame: pd.DataFrame, targets: np.ndarray, costs: dict) -> dict:
    import math

    commission_rate = costs["commission_rate"]
    min_commission = costs["min_commission"]
    slip = costs["slippage_bps"] / 10_000.0
    stamp = costs["stamp_duty"]
    initial = 1_000_000.0
    open_ = frame["open"].astype(float).to_numpy()
    close = frame["close"].astype(float).to_numpy()
    volume = frame.get("volume", pd.Series(np.ones(len(frame)))).astype(float).to_numpy()
    n = len(frame)
    cash, qty, entry_price, entry_idx, entry_fee = initial, 0.0, 0.0, 0, 0.0
    trades, equity = [], np.empty(n)
    for i in range(n):
        target = 1 if targets[i] > 0.5 else 0
        can_trade = open_[i] > 0 and close[i] > 0 and volume[i] > 0
        if qty > 0 and target == 0 and can_trade:
            fill = _round_tick(open_[i] * (1 - slip))
            notional = fill * qty
            fee = max(notional * commission_rate, min_commission) + notional * stamp
            cash += notional - fee
            trades.append({"open_index": entry_idx, "close_index": i, "pnl": (fill - entry_price) * qty - entry_fee - fee,
                           "open_date": frame["date"].iloc[entry_idx].date(), "close_date": frame["date"].iloc[i].date(),
                           "open_price": entry_price, "close_price": fill, "size": qty})
            qty, entry_price, entry_fee = 0.0, 0.0, 0.0
        if qty == 0 and target == 1 and can_trade:
            fill = _round_tick(open_[i] * (1 + slip))
            q = math.floor(cash * 0.95 / (fill * 100)) * 100
            if q > 0:
                notional = fill * q
                fee = max(notional * commission_rate, min_commission)
                cash -= notional + fee
                qty, entry_price, entry_idx, entry_fee = float(q), fill, i, fee
        equity[i] = cash + qty * close[i]
    if qty > 0:
        i = n - 1
        fill = _round_tick(close[i] * (1 - slip))
        notional = fill * qty
        fee = max(notional * commission_rate, min_commission) + notional * stamp
        cash += notional - fee
        trades.append({"open_index": entry_idx, "close_index": i, "pnl": (fill - entry_price) * qty - entry_fee - fee,
                       "open_date": frame["date"].iloc[entry_idx].date(), "close_date": frame["date"].iloc[i].date(),
                       "open_price": entry_price, "close_price": fill, "size": qty})
        equity[i] = cash
    eq = pd.Series(equity)
    return {"equity": eq, "returns": eq.pct_change().fillna(0.0), "trades": trades}


def stats_on_slice(run: dict, lo: int, hi: int) -> dict:
    """区间指标：起点 = 第 lo-1 根收盘权益（即 lo 根开盘前的资金），包含 lo 根当日收益。"""
    equity = run["equity"]
    seg = equity.iloc[lo - 1:hi] if lo > 0 else equity.iloc[lo:hi]
    trades = [t for t in run["trades"] if lo <= t["open_index"] < hi]
    return summarize(seg, trades, bars=hi - lo)


INIT = 1_000_000.0


def summarize_sim(run: dict, n_bars: int | None = None) -> dict:
    """回测结果 -> 区间指标。equity[0] 已含第 0 根收益，故前置初始资金作为起点。"""
    eq = pd.concat([pd.Series([INIT]), run["equity"].reset_index(drop=True)], ignore_index=True)
    return summarize(eq, run["trades"], bars=(len(run["equity"]) if n_bars is None else n_bars))


def run_walkforward(
    feat: pd.DataFrame,
    specs: list[dict],
    folds: list[dict],
    *,
    costs_name: str = "base",
    include_v1: bool = True,
    label: str = "",
) -> dict:
    costs = COST_SETS[costs_name]
    signals = build_signals(feat, specs)
    names = list(signals)

    # 每个候选跑一次全窗回测，训练/测试指标都用它的收益切片（信号因果 → 无泄漏）
    runs = {name: fast_backtest(feat, signals[name], **costs) for name in names}

    fold_rows = []
    chosen = []
    for k, fold in enumerate(folds):
        tr = [stats_on_slice(runs[name], fold["train_start"], fold["train_end"]) for name in names]
        eligible = [(i, tr[i]) for i in range(len(names)) if tr[i]["trades"] >= 4]
        pool = eligible if eligible else list(enumerate(tr))
        best_i, best = max(pool, key=lambda item: (item[1]["sharpe"], item[1]["annual_return"]))
        name = names[best_i]
        test = stats_on_slice(runs[name], fold["test_start"], fold["test_end"])
        v1_test = stats_on_slice(runs["M10_base"], fold["test_start"], fold["test_end"]) if include_v1 else None
        chosen.append(name)
        fold_rows.append(
            {
                "fold": k,
                "train_start_date": str(feat["date"].iloc[fold["train_start"]].date()),
                "train_end_date": str(feat["date"].iloc[fold["train_end"] - 1].date()),
                "test_start_date": str(feat["date"].iloc[fold["test_start"]].date()),
                "test_end_date": str(feat["date"].iloc[fold["test_end"] - 1].date()),
                "n_candidates": len(eligible),
                "selected": name,
                "train_sharpe": round(best["sharpe"], 4),
                "train_annual": round(best["annual_return"], 6),
                "train_trades": best["trades"],
                "test_annual": round(test["annual_return"], 6),
                "test_dd": round(test["max_drawdown"], 6),
                "test_sharpe": round(test["sharpe"], 4),
                "test_trades": test["trades"],
                "v1_test_annual": round(v1_test["annual_return"], 6) if v1_test else None,
                "v1_test_dd": round(v1_test["max_drawdown"], 6) if v1_test else None,
                "v1_test_trades": v1_test["trades"] if v1_test else None,
            }
        )

    # ---- 口径 A：连续拼接（不强制折末平仓）
    oos_start, oos_end = folds[0]["test_start"], folds[-1]["test_end"]
    frame_oos = feat.iloc[oos_start:oos_end].reset_index(drop=True)
    targets = np.empty(len(frame_oos), dtype=float)
    for fold, name in zip(folds, chosen):
        sig = signals[name]
        lo, hi = fold["test_start"], fold["test_end"]
        for g in range(lo, hi):
            local = g - oos_start
            targets[local] = sig[g - 1] if g > 0 else 0.0
    run_cont = _simulate(frame_oos, targets, costs)
    oos_cont = summarize_sim(run_cont)

    # v1 同 OOS 日期（连续）
    v1_sig = signals["M10_base"]
    v1_targets = np.array([v1_sig[g - 1] if g > 0 else 0.0 for g in range(oos_start, oos_end)], dtype=float)
    run_v1_cont = _simulate(frame_oos, v1_targets, costs)
    oos_v1_cont = summarize_sim(run_v1_cont)

    # ---- 口径 B：逐折重置资金后串联（对照 v2 可能的做法）
    fold_equities = []
    fold_trades = 0
    for fold, name in zip(folds, chosen):
        lo, hi = fold["test_start"], fold["test_end"]
        sub = feat.iloc[lo:hi].reset_index(drop=True)
        tgt = np.array([signals[name][g - 1] if g > 0 else 0.0 for g in range(lo, hi)], dtype=float)
        r = _simulate(sub, tgt, costs)
        fold_equities.append(r["returns"])
        fold_trades += len(r["trades"])
    oos_rets_reset = pd.concat(fold_equities, ignore_index=True)
    oos_eq_reset = compound_returns(oos_rets_reset) * INIT
    oos_reset = summarize(oos_eq_reset, [], initial=INIT, bars=len(oos_rets_reset))
    oos_reset["trades"] = fold_trades

    # 逐折 v1 重置对照
    v1_fold_rets = []
    for fold in folds:
        lo, hi = fold["test_start"], fold["test_end"]
        sub = feat.iloc[lo:hi].reset_index(drop=True)
        tgt = np.array([v1_sig[g - 1] if g > 0 else 0.0 for g in range(lo, hi)], dtype=float)
        v1_fold_rets.append(_simulate(sub, tgt, costs)["returns"])
    v1_reset = summarize(compound_returns(pd.concat(v1_fold_rets, ignore_index=True)) * INIT, [],
                         initial=INIT, bars=len(folds) * 126)

    fold_wins = sum(1 for row in fold_rows if row["test_annual"] >= row["v1_test_annual"])
    return {
        "label": label,
        "costs": costs_name,
        "folds": fold_rows,
        "fold_win_rate": fold_wins / len(fold_rows),
        "selected_variants": chosen,
        "oos_continuous": {**oos_cont, "start": str(frame_oos["date"].iloc[0].date()), "end": str(frame_oos["date"].iloc[-1].date())},
        "v1_same_oos_continuous": oos_v1_cont,
        "oos_per_fold_reset": oos_reset,
        "v1_per_fold_reset": v1_reset,
        "excess_annual_pp": round((oos_cont["annual_return"] - oos_v1_cont["annual_return"]) * 100, 3),
        "dd_delta_pp": round((oos_cont["max_drawdown"] - oos_v1_cont["max_drawdown"]) * 100, 3),
    }


def full_sample_table(feat: pd.DataFrame, specs: list[dict], costs_name: str = "base") -> list[dict]:
    costs = COST_SETS[costs_name]
    rows = []
    for spec in specs:
        sig = np.nan_to_num(np.asarray(spec["build"](feat), dtype=float), nan=0.0)
        run = fast_backtest(feat, sig, **costs)
        s = summarize(run["equity"], run["trades"])
        rows.append({"name": spec["name"], **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in s.items()}})
    return rows


def main() -> None:
    feat_all = causal_features(load_features("512100"))
    feat = window(feat_all).reset_index(drop=True)
    specs = candidate_specs()
    folds = make_folds(len(feat), 504, 126, 126)
    print(f"主标的 512100：{len(feat)} 根，{len(folds)} 折，候选 {len(specs)} 个")
    for f in folds:
        print("  fold", f, str(feat.date.iloc[f["test_start"]].date()), "→", str(feat.date.iloc[f["test_end"] - 1].date()))

    result = {"instrument": "512100", "n_bars": len(feat), "n_candidates": len(specs),
              "fold_spec": {"train": 504, "test": 126, "step": 126, "start": START, "end": END}}
    for costs_name in ("base", "conservative"):
        wf = run_walkforward(feat, specs, folds, costs_name=costs_name)
        result[costs_name] = wf
        print(f"\n--- 成本口径 {costs_name} ---")
        print(pd.DataFrame(wf["folds"])[
            ["fold", "selected", "train_sharpe", "test_annual", "test_dd", "test_trades", "v1_test_annual", "v1_test_dd"]
        ].to_string(index=False))
        print("OOS 连续   :", {k: round(v, 4) if isinstance(v, float) else v for k, v in wf["oos_continuous"].items()})
        print("v1 同OOS   :", {k: round(v, 4) if isinstance(v, float) else v for k, v in wf["v1_same_oos_continuous"].items()})
        print("OOS 逐折重置:", {k: round(v, 4) if isinstance(v, float) else v for k, v in wf["oos_per_fold_reset"].items()})
        print(f"折胜率 {wf['fold_win_rate']:.0%} | 超额年化 {wf['excess_annual_pp']:+.2f}pp | 回撤差 {wf['dd_delta_pp']:+.2f}pp")

    result["full_sample"] = full_sample_table(feat, specs)

    # ---- 跨标的 159845：同一折 spec
    feat2_all = causal_features(load_features("159845"))
    feat2 = window(feat2_all).reset_index(drop=True)
    folds2 = make_folds(len(feat2), 504, 126, 126)
    print(f"\n159845：{len(feat2)} 根，{len(folds2)} 折")
    wf2 = run_walkforward(feat2, specs, folds2, costs_name="base", label="159845")
    result["cross_159845"] = wf2
    print("OOS 连续   :", {k: round(v, 4) if isinstance(v, float) else v for k, v in wf2["oos_continuous"].items()})
    print("v1 同OOS   :", {k: round(v, 4) if isinstance(v, float) else v for k, v in wf2["v1_same_oos_continuous"].items()})
    print(f"折胜率 {wf2['fold_win_rate']:.0%} | 超额年化 {wf2['excess_annual_pp']:+.2f}pp | 回撤差 {wf2['dd_delta_pp']:+.2f}pp")

    # 数据日期对齐差异
    result["cross_159845"]["extra_trading_day_vs_512100"] = sorted(
        set(feat2["date"].dt.date) - set(feat["date"].dt.date)
    )[:5]

    RESULTS.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n写入 {RESULTS}")


if __name__ == "__main__":
    main()
