"""v2 审计 3：独立 OOS 复算 + 显著性 + 对抗性检验。

- 用研究方的候选定义（被审计对象）与折日期，但用我方独立撮合/指标/选参实现；
- 复算 v2（逐折选择）与 v1 的 OOS 706 根指标，对照研究报告 15.68% / 16.61%；
- 配对 bootstrap（iid + 块）检验超额显著性；
- 换折边界（多组 train/test）、随机候选选择零分布；
- 159845 跨标的复算；premium 污染日敏感性。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "research"))
import walkforward as wf  # noqa: E402  被审计对象（候选定义/折日期）
from common import summarize  # noqa: E402

OUT = HERE / "oos_audit.json"
INIT = 1_000_000.0


# ------------------------------------------------------------------ 我方独立撮合（与平台逐笔一致）
def sim(frame: pd.DataFrame, targets: np.ndarray) -> dict:
    o = frame["open"].to_numpy(float); c = frame["close"].to_numpy(float)
    v = frame["volume"].to_numpy(float); n = len(frame)
    cash, qty, ei, ep, ef = INIT, 0.0, -1, 0.0, 0.0
    trades, equity = [], np.empty(n)
    for i in range(n):
        target = 1 if targets[i] > 0.5 else 0
        can = o[i] > 0 and c[i] > 0 and v[i] > 0
        if qty > 0 and target == 0 and can:
            i2 = i
            fill = round(np.floor(o[i2] * (1 - 1e-4) / 0.001 + 0.5) * 0.001, 8)
            notional = fill * qty
            cash += notional - max(notional * 3e-4, 5.0)
            trades.append({"open_idx": ei, "close_idx": i, "pnl": (fill - ep) * qty - ef - max(notional * 3e-4, 5.0)})
            qty, ei, ep, ef = 0.0, -1, 0.0, 0.0
        if qty == 0 and target == 1 and can:
            fill = round(np.floor(o[i] * (1 + 1e-4) / 0.001 + 0.5) * 0.001, 8)
            q = int(np.floor(cash * 0.95 / (fill * 100))) * 100
            if q > 0:
                notional = fill * q
                fee = max(notional * 3e-4, 5.0)
                cash -= notional + fee
                qty, ei, ep, ef = float(q), i, fill, fee
        equity[i] = cash + qty * c[i]
    if qty > 0:
        i = n - 1
        fill = round(np.floor(c[i] * (1 - 1e-4) / 0.001 + 0.5) * 0.001, 8)
        notional = fill * qty
        fee = max(notional * 3e-4, 5.0)
        cash += notional - fee
        trades.append({"open_idx": ei, "close_idx": i, "pnl": (fill - ep) * qty - ef - fee})
        equity[i] = cash
    return {"equity": pd.Series(equity), "trades": trades}


def perf(equity: pd.Series, trades: list[dict], start: int, convention: str = "clean") -> dict:
    """OOS 指标。clean：起点=第 start-1 根收盘（含 start 根当日收益）；
    research：起点=equity[start]（研究报告 perf(start) 口径，少算 start 根当日收益）。"""
    if convention == "research":
        seg = equity.iloc[start:]
    else:
        seg = equity.iloc[start - 1:] if start > 0 else equity
    base = float(seg.iloc[0]); total = float(seg.iloc[-1] / base - 1)
    n = len(seg) - 1 if convention == "clean" else len(seg)
    annual = (1 + total) ** (252 / n) - 1 if n > 0 else 0.0
    rets = seg.pct_change().dropna()
    sd = float(rets.std(ddof=1))
    sharpe = float((rets.mean() - 0.02 / 252) / sd * np.sqrt(252)) if sd > 0 else 0.0
    dd = float((seg / seg.cummax() - 1).min())
    n_tr = len([t for t in trades if t["open_idx"] >= start])
    return {"total_return": round(total, 6), "annual_return": round(float(annual), 6),
            "max_drawdown": round(dd, 6), "sharpe": round(sharpe, 4), "trades": n_tr, "bars": n}



def targets_from(folds: list[dict], matrix: np.ndarray, chosen: list[int], n: int) -> np.ndarray:
    targets = np.zeros(n)
    for fold, j in zip(folds, chosen):
        te0, te1 = fold["te0"], fold["te1"]
        targets[te0] = matrix[j, te0 - 1]
        if te1 - 1 > te0:
            targets[te0 + 1:te1] = matrix[j, te0:te1 - 1]
    return targets


def select_my(o, c, v, matrix, fold) -> tuple[int, list[dict]]:
    tr0, tr1 = fold["tr0"], fold["tr1"]
    rows = []
    for j in range(matrix.shape[0]):
        targets = wf.targets_from_signal(matrix[j, tr0:tr1])
        r = sim(pd.DataFrame({"open": o[tr0:tr1], "close": c[tr0:tr1], "volume": v[tr0:tr1]}), targets)
        p = perf(r["equity"], r["trades"], 0)
        rows.append({"idx": j, "sharpe": p["sharpe"], "annual": p["annual_return"], "trades": p["trades"]})
    pool = [r for r in rows if r["trades"] >= 4] or rows
    best = max(pool, key=lambda r: (r["sharpe"], r["annual"]))
    return best["idx"], rows


def run_wf_their_library(code: str, train: int = 504, test: int = 126, step: int = 126) -> dict:
    df = wf.load_instrument(code)
    cands, matrix = wf.build_candidates(df)
    o, c, v = wf.arrays(df)
    ref = wf.load_instrument("512100")
    date_folds = wf.make_date_folds(ref["date"], train, test, step)
    folds = wf.map_folds(df["date"], date_folds)
    n = len(df)
    chosen, fold_rows = [], []
    for fold in folds:
        j, rows = select_my(o, c, v, matrix, fold)
        chosen.append(j)
        fold_rows.append({"fold": fold["idx"], "test_start": fold["test_start"], "test_end": fold["test_end"],
                          "test_bars": fold["test_bars"], "selected": cands[j]["name"],
                          "train_sharpe": round(rows[j]["sharpe"], 4), "train_trades": rows[j]["trades"]})
    os_start = folds[0]["te0"]
    v2_targets = targets_from(folds, matrix, chosen, n)
    v1_targets = wf.fixed_targets(n, matrix[0], os_start)
    r2 = sim(df, v2_targets); r1 = sim(df, v1_targets)
    p2 = perf(r2["equity"], r2["trades"], os_start, "research")
    p1 = perf(r1["equity"], r1["trades"], os_start, "research")
    p2_clean = perf(r2["equity"], r2["trades"], os_start, "clean")
    p1_clean = perf(r1["equity"], r1["trades"], os_start, "clean")
    eq2 = r2["equity"].to_numpy(float)
    eq1 = r1["equity"].to_numpy(float)
    rets2 = eq2[os_start:] / eq2[os_start - 1:-1] - 1.0
    rets1 = eq1[os_start:] / eq1[os_start - 1:-1] - 1.0
    assert len(rets2) == len(rets1) and np.isfinite(rets2).all() and np.isfinite(rets1).all()
    fold_ret2 = [r2["equity"].iloc[f["te1"] - 1] / r2["equity"].iloc[f["te0"] - 1] - 1 for f in folds]
    fold_ret1 = [r1["equity"].iloc[f["te1"] - 1] / r1["equity"].iloc[f["te0"] - 1] - 1 for f in folds]
    for row, a, b in zip(fold_rows, fold_ret2, fold_ret1):
        row["v2_fold_ret"] = round(float(a), 6); row["v1_fold_ret"] = round(float(b), 6)
        row["win"] = bool(a >= b - 1e-12)
    return {"instrument": code, "folds": fold_rows, "chosen": [cands[j]["name"] for j in chosen],
            "v2": p2, "v1": p1, "v2_clean": p2_clean, "v1_clean": p1_clean,
            "annual_diff_pp": round((p2["annual_return"] - p1["annual_return"]) * 100, 3),
            "mdd_diff_pp": round((p2["max_drawdown"] - p1["max_drawdown"]) * 100, 3),
            "fold_win_rate": round(sum(1 for a, b in zip(fold_ret2, fold_ret1) if a >= b - 1e-12) / len(folds), 4),
            "n_folds": len(folds), "oos_bars": int(folds[-1]["te1"] - folds[0]["te0"]),
            "_rets2": rets2, "_rets1": rets1, "_fold_ret2": fold_ret2, "_fold_ret1": fold_ret1}


def bootstrap(r2: np.ndarray, r1: np.ndarray, n_boot: int = 2000, seed: int = 42, block: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    n = len(r2)
    if block <= 1:
        idx = rng.integers(0, n, size=(n_boot, n))
    else:
        n_blocks = int(np.ceil(n / block))
        starts = rng.integers(0, n - block + 1, size=(n_boot, n_blocks))
        idx = np.empty((n_boot, n_blocks * block), dtype=int)
        for k in range(n_blocks):
            idx[:, k * block:(k + 1) * block] = starts[:, [k]] + np.arange(block)
        idx = idx[:, :n]
    a2 = np.prod(1 + r2[idx], axis=1) ** (252 / n) - 1
    a1 = np.prod(1 + r1[idx], axis=1) ** (252 / n) - 1
    d = (a2 - a1) * 100
    return {"n_obs": n, "n_boot": n_boot, "block": block,
            "mean_diff_pp": round(float(d.mean()), 3),
            "ci95": [round(float(np.percentile(d, 2.5)), 3), round(float(np.percentile(d, 97.5)), 3)],
            "prob_v2_better": round(float((d > 0).mean()), 4)}


def random_selection_null(code: str, n_draw: int = 2000, seed: int = 20261107) -> dict:
    """随机选择零分布：每折从合格候选中均匀抽一个，拼 OOS。"""
    df = wf.load_instrument(code)
    cands, matrix = wf.build_candidates(df)
    o, c, v = wf.arrays(df)
    ref = wf.load_instrument("512100")
    folds = wf.map_folds(df["date"], wf.make_date_folds(ref["date"], 504, 126, 126))
    n = len(df)
    # 每折每候选的区间收益（OOS 内独立计算，起点=该候选在 te0-1 的信号）
    fold_rets = np.zeros((len(folds), matrix.shape[0]))
    eligible = []
    for k, fold in enumerate(folds):
        tr0, tr1 = fold["tr0"], fold["tr1"]
        ok = []
        for j in range(matrix.shape[0]):
            # 训练窗资格
            r = sim(pd.DataFrame({"open": o[tr0:tr1], "close": c[tr0:tr1], "volume": v[tr0:tr1]}),
                    wf.targets_from_signal(matrix[j, tr0:tr1]))
            if perf(r["equity"], r["trades"], 0)["trades"] >= 4:
                ok.append(j)
            sub = pd.DataFrame({"open": o[fold["te0"]:fold["te1"]], "close": c[fold["te0"]:fold["te1"]],
                                "volume": v[fold["te0"]:fold["te1"]]})
            tgt = np.array([matrix[j, g - 1] if g > 0 else 0.0 for g in range(fold["te0"], fold["te1"])], dtype=float)
            rr = sim(sub, tgt)
            fold_rets[k, j] = rr["equity"].iloc[-1] / INIT - 1
        eligible.append(ok if ok else list(range(matrix.shape[0])))
    rng = np.random.default_rng(seed)
    out = np.empty(n_draw)
    for d in range(n_draw):
        gross = 1.0
        for k in range(len(folds)):
            j = eligible[k][rng.integers(0, len(eligible[k]))]
            gross *= 1.0 + fold_rets[k, j]
        out[d] = gross ** (252 / (folds[-1]["te1"] - folds[0]["te0"])) - 1
    return {"n_draw": n_draw, "eligible_per_fold": [len(e) for e in eligible],
            "random_annual_median": round(float(np.median(out)), 4),
            "random_annual_p5": round(float(np.percentile(out, 5)), 4),
            "random_annual_p95": round(float(np.percentile(out, 95)), 4),
            "_draws": out}


def wf_idx_lookup(cands, name):
    return next(i for i, c in enumerate(cands) if c["name"] == name)


def main() -> None:
    out: dict = {}
    print("=== 512100 主口径（研究方候选库 + 我方选参/撮合）===")
    base = run_wf_their_library("512100", 504, 126, 126)
    print("chosen:", base["chosen"])
    print("v2:", base["v2"]); print("v1:", base["v1"])
    print(f"diff {base['annual_diff_pp']:+.2f}pp, fold win {base['fold_win_rate']:.1%}, folds {base['n_folds']}, OOS {base['oos_bars']}")
    print(pd.DataFrame(base["folds"])[["fold", "test_start", "test_end", "test_bars", "selected", "train_sharpe",
                                       "v2_fold_ret", "v1_fold_ret", "win"]].to_string(index=False))
    out["main_512100"] = {k: v for k, v in base.items() if not k.startswith("_")}
    out["main_512100"]["bootstrap_iid"] = bootstrap(base["_rets2"], base["_rets1"], 2000, 42, 1)
    out["main_512100"]["bootstrap_block20"] = bootstrap(base["_rets2"], base["_rets1"], 2000, 42, 20)
    print("bootstrap iid:", out["main_512100"]["bootstrap_iid"])
    print("bootstrap block20:", out["main_512100"]["bootstrap_block20"])

    # 随机选择零分布（每折均匀抽合格候选）
    rnd = random_selection_null("512100", 1000)
    draws = rnd.pop("_draws")
    rnd["actual_v2_annual"] = base["v2"]["annual_return"]
    rnd["actual_percentile_in_null"] = round(float((draws < base["v2"]["annual_return"]).mean()), 4)
    rnd["v1_annual"] = base["v1"]["annual_return"]
    rnd["v1_percentile_in_null"] = round(float((draws < base["v1"]["annual_return"]).mean()), 4)
    out["random_selection"] = rnd
    print("random selection null:", rnd)

    # 换折边界
    print("\n=== 换折边界 ===")
    variants = {"504/126/126": (504, 126, 126), "756/63/63": (756, 63, 63), "378/63/63": (378, 63, 63),
                "504/63/63": (504, 63, 63), "630/126/126": (630, 126, 126), "252/126/126": (252, 126, 126)}
    out["fold_variants"] = {}
    for name, (tr, te, st) in variants.items():
        try:
            r = run_wf_their_library("512100", tr, te, st)
            out["fold_variants"][name] = {k: v for k, v in r.items() if not k.startswith("_")}
            print(f"  {name:14s} folds={r['n_folds']} OOS={r['oos_bars']:4d} v2={r['v2']['annual_return']:+.2%} "
                  f"v1={r['v1']['annual_return']:+.2%} diff={r['annual_diff_pp']:+.2f}pp win={r['fold_win_rate']:.0%} "
                  f"mdd_diff={r['mdd_diff_pp']:+.2f}pp")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name}: 失败 {type(exc).__name__}: {exc}")
            out["fold_variants"][name] = {"error": str(exc)}

    # 159845 跨标的
    print("\n=== 159845 跨标的 ===")
    cross = run_wf_their_library("159845", 504, 126, 126)
    out["cross_159845"] = {k: v for k, v in cross.items() if not k.startswith("_")}
    out["cross_159845"]["bootstrap_iid"] = bootstrap(cross["_rets2"], cross["_rets1"], 2000, 42, 1)
    print("chosen:", cross["chosen"])
    print("v2:", cross["v2"]); print("v1:", cross["v1"])
    print(f"diff {cross['annual_diff_pp']:+.2f}pp fold win {cross['fold_win_rate']:.1%}")

    # 159845 premium 污染日敏感性：把两个折算错位日 premium 置 NaN 后重算候选
    print("\n=== premium 污染日敏感性（159845）===")
    raw = pd.read_csv(wf.SRC / "features_159845.csv", parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    bad_mask = raw["date"].isin(pd.to_datetime(["2022-08-01", "2023-02-28"]))
    raw2 = raw.copy()
    raw2.loc[bad_mask, "premium"] = np.nan
    raw2["premium"] = raw2["premium"].interpolate(limit_direction="both")
    ind2 = wf.build_indicators(raw2)
    ind2 = ind2[(ind2["date"] >= wf.WINDOW_START) & (ind2["date"] <= wf.WINDOW_END)].reset_index(drop=True)
    cands2, matrix2 = wf.build_candidates(ind2)
    # 用原折与选择序列评估信号差异
    df = wf.load_instrument("159845")
    cands, matrix = wf.build_candidates(df)
    diff_bars = int((np.abs(matrix - matrix2) > 1e-12).sum())
    out["premium_sensitivity_159845"] = {
        "candidate_signal_changed_bars": diff_bars,
        "premium_gates_affected": [name for name in ("prem_premium_gt0", "prem_premium_chg5_gt0", "prem_premium_lt_q80")
                                   if np.abs(matrix[wf_idx_lookup(cands, name)] - matrix2[wf_idx_lookup(cands2, name)]).sum() > 0],
        "note": "两个折算错位日 premium 置 NaN 线性插值后重算：若被波及候选信号条数少，则跨标的结论不受影响",
    }
    print(out["premium_sensitivity_159845"])

    # 部分末折是否影响规则③：仅 5 个满折的折胜率
    full_folds = [r for r in base["folds"] if r["test_bars"] == 126]
    if full_folds:
        out["main_512100"]["fold_win_rate_full_folds_only"] = round(
            sum(1 for r in full_folds if r["win"]) / len(full_folds), 4)

    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n写入 {OUT}")


if __name__ == "__main__":
    main()
