# -*- coding: utf-8 -*-
"""独立回测审计：从落盘 equity.csv + trades.csv 复算核心指标，核对 T+1 执行 / 费用滑点 / 期末强平，
并手工核对若干笔交易 PnL；结果与 metrics.json、README 表格比对。

数据源：verify/baseline/bt_snapshot（审计开始时对 output/backtest 的快照，避免并发写干扰）。
输出 verify/output/backtest_audit.json
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "verify" / "output"
SNAP = ROOT / "verify" / "baseline" / "bt_final"
OUT.mkdir(parents=True, exist_ok=True)
MODELS = ["trend", "swing", "oscillation", "ml_svm", "ml_lstm", "ml_gbdt", "ml_rf", "ensemble"]
DISPLAY = {"trend": "趋势模型", "swing": "波段模型", "oscillation": "震荡模型",
           "ml_svm": "机器学习-SVM", "ml_lstm": "机器学习-LSTM",
           "ml_gbdt": "机器学习-XGBoost", "ml_rf": "机器学习-RandomForest",
           "ensemble": "综合信号", "buy_and_hold": "买入持有（基准）"}
CAP, MULT, SLIP, FEE_RATE, TRADING_DAYS = 50000.0, 10.0, 0.5, 1e-6, 252

res: dict = {}


def rec(k, v):
    res[k] = v
    print(f"[{k}] {json.dumps(v, ensure_ascii=False, default=str)[:1000]}")


metrics_all = json.loads((SNAP / "metrics.json").read_text(encoding="utf-8"))
res["metrics_generated_at"] = metrics_all.get("generated_at")
res["metrics_warnings"] = metrics_all.get("warnings")

PERIODS = {"全样本": ("2019-01-02", None), "样本内": ("2019-01-02", "2022-12-31"),
           "样本外": ("2023-01-02", None)}


def read_csv_any(path: Path) -> pd.DataFrame:
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return pd.read_csv(path, encoding=enc)
        except Exception:
            continue
    raise RuntimeError(f"无法读取 {path}")


def recompute(eq: pd.DataFrame, trades: pd.DataFrame, start, end):
    """从落盘 CSV 独立复算指标（与 sm.evaluate 同口径的独立实现）。"""
    daily = eq.copy()
    if start:
        daily = daily[daily["date"] >= start]
    if end:
        daily = daily[daily["date"] <= end]
    daily = daily.reset_index(drop=True)
    if start:
        prev = eq[eq["date"] < start]
        base = float(prev["equity"].iloc[-1]) if len(prev) else CAP
    else:
        base = CAP
    e = daily["equity"].to_numpy(float)
    end_eq = float(e[-1])
    ret = end_eq / base - 1.0
    n = len(daily)
    ann = (1.0 + ret) ** (TRADING_DAYS / n) - 1.0 if ret > -1.0 else -1.0
    r = pd.Series(e).pct_change().dropna()
    vol = float(r.std(ddof=1) * math.sqrt(TRADING_DAYS)) if len(r) > 2 else 0.0
    sharpe = float(r.mean() / r.std(ddof=1) * math.sqrt(TRADING_DAYS)) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0
    peak = np.maximum.accumulate(e)
    mdd = float((e / peak - 1.0).min())
    calmar = ann / abs(mdd) if mdd < 0 else 0.0
    t = trades.copy()
    if start:
        t = t[t["exit_date"] >= start]
    if end:
        t = t[t["exit_date"] <= end]
    wins = t[t["pnl"] > 0]
    losses = t[t["pnl"] < 0]
    win_rate = float(len(wins) / len(t)) if len(t) else 0.0
    gw = float(wins["pnl"].sum()) if len(wins) else 0.0
    gl = float(losses["pnl"].sum()) if len(losses) else 0.0
    pf = gw / abs(gl) if gl < 0 else (float("inf") if gw > 0 else 0.0)
    return {
        "bars": n, "start": str(daily["date"].iloc[0]), "end": str(daily["date"].iloc[-1]),
        "base_equity": round(base, 2), "end_equity": round(end_eq, 2),
        "ret": ret, "ann": ann, "vol": vol, "sharpe": sharpe, "mdd": mdd, "calmar": calmar,
        "trades": int(len(t)), "win_rate": win_rate,
        "profit_factor": (round(pf, 4) if np.isfinite(pf) else 999.0),
        "avg_win": round(float(wins["pnl"].mean()), 2) if len(wins) else 0.0,
        "avg_loss": round(float(losses["pnl"].mean()), 2) if len(losses) else 0.0,
        "exposure": float((daily["position"] != 0).mean()),
        "fees": round(float(t["fees"].sum()), 2) if len(t) else 0.0,
    }


def rel_ok(a, b, tol=1e-3):
    if a is None or b is None:
        return None
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    if abs(b) < 1e-12:
        return abs(a - b) < tol * max(1.0, abs(a))
    return abs(a - b) / abs(b) <= tol


model_rows = {}
for key in MODELS:
    eq = read_csv_any(SNAP / f"{key}__equity.csv")
    tr = read_csv_any(SNAP / f"{key}__trades.csv")
    entry = {"csv_rows": int(len(eq)), "trade_rows": int(len(tr))}
    entry["date_sorted_unique"] = bool(eq["date"].is_monotonic_increasing and not eq["date"].duplicated().any())
    entry["equity_range"] = [str(eq["date"].iloc[0]), str(eq["date"].iloc[-1])]
    pos = eq["position"].to_numpy(int)
    tgt = eq["target"].to_numpy(int)
    close = eq["close"].to_numpy(float)
    eqv = eq["equity"].to_numpy(float)
    open_ = eq["open"].to_numpy(float)
    # position == target（target 列已是「T-1 信号，T 执行」的 desired 序列；不等价仅来自 skip/margin）
    dev = int((pos != tgt).sum())
    entry["position_ne_target_rows"] = dev
    # 逐日盯市恒等式：无仓位变化日 equity 变化 = position * Δclose * mult（末日强平除外）
    resid = []
    for i in range(1, len(eq) - 1):
        if pos[i] == pos[i - 1] and pos[i] != 0:
            predicted = eqv[i - 1] + pos[i] * (close[i] - close[i - 1]) * MULT
            resid.append(abs(predicted - eqv[i]))
    resid_arr = np.asarray(resid) if resid else np.asarray([0.0])
    entry["mtm_resid_max"] = round(float(resid_arr.max()), 6)
    entry["mtm_resid_over_0.01"] = int((resid_arr > 0.01).sum())
    # 权益峰值/回撤列自洽
    peak = np.maximum.accumulate(eqv)
    dd = eqv / peak - 1.0
    entry["peak_col_max_err"] = round(float(np.abs(peak - eq["peak"].to_numpy(float)).max()), 6)
    entry["drawdown_col_max_err"] = round(float(np.abs(dd - eq["drawdown"].to_numpy(float)).max()), 6)
    # 期末强平：若末日 desired target != 0（有持仓），必须有一笔末日 eod_close；修复后末行 position==0
    last_open = int(pos[-1]) != 0
    eod_needed = int(tgt[-1]) != 0
    entry["last_row_position_col"] = int(pos[-1])
    entry["last_row_position_zero"] = int(pos[-1]) == 0
    entry["eod_needed"] = eod_needed
    last_tr = tr.iloc[-1] if len(tr) else None
    entry["last_trade_exit_date"] = str(last_tr["exit_date"]) if last_tr is not None else None
    entry["last_trade_reason"] = str(last_tr["reason"]) if last_tr is not None else None
    entry["eod_close_present"] = bool(
        (not eod_needed)
        or (
            last_tr is not None
            and str(last_tr["exit_date"]) == str(eq["date"].iloc[-1])
            and str(last_tr["reason"]) == "eod_close"
            and int(pos[-1]) == 0
        )
    )
    # 记账恒等式：期末权益 = 初始本金 + Σ已实现 pnl（逐笔 pnl 按分取整，容差 0.005×笔数）
    if len(tr):
        acc_err = float(abs(50000.0 + tr["pnl"].sum() - eqv[-1]))
        entry["equity_vs_trade_pnl_err"] = round(acc_err, 6)
        entry["equity_identity_tol"] = round(0.005 * len(tr), 4)
        entry["equity_identity_ok"] = acc_err <= 0.005 * len(tr) + 1e-6
        entry["trades_pnl_sum"] = round(float(tr["pnl"].sum()), 4)
        entry["fees_sum"] = round(float(tr["fees"].sum()), 4)
    if len(tr):
        entry["last_trade"] = {k_: (float(v) if isinstance(v, (int, float, np.floating)) and k_ in
                                    ("entry_price", "exit_price", "pnl", "fees") else v)
                               for k_, v in tr.iloc[-1].items()}
    # 指标复算与 metrics.json 比对
    mk = metrics_all["models"][key]["periods"]
    cmp = {}
    for pname, (s, e) in PERIODS.items():
        mine = recompute(eq, tr, s, e)
        ref = mk[pname]
        row = {}
        for f in ["ret", "ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "exposure", "fees"]:
            row[f] = {"mine": mine[f], "ref": ref[f], "ok": rel_ok(mine[f], ref[f])}
        row["trades"] = {"mine": mine["trades"], "ref": ref["trades"], "ok": mine["trades"] == ref["trades"]}
        row["bars"] = {"mine": mine["bars"], "ref": ref["bars"], "ok": mine["bars"] == ref["bars"]}
        row["start"] = {"mine": mine["start"], "ref": ref["start"], "ok": mine["start"] == ref["start"]}
        row["end"] = {"mine": mine["end"], "ref": ref["end"], "ok": mine["end"] == ref["end"]}
        row["base_equity"] = {"mine": mine["base_equity"], "ref": ref["base_equity"],
                              "ok": rel_ok(mine["base_equity"], ref["base_equity"])}
        row["end_equity"] = {"mine": mine["end_equity"], "ref": ref["end_equity"],
                             "ok": rel_ok(mine["end_equity"], ref["end_equity"])}
        row["_fail_fields"] = [f for f in row if isinstance(row[f], dict) and row[f].get("ok") is False]
        cmp[pname] = row
    entry["metrics_compare"] = cmp
    model_rows[key] = entry

res["models"] = model_rows

# ---------------------------------------------------------------- 手工核对交易
manual = []
for key in ["trend", "swing", "ensemble"]:
    eq = read_csv_any(SNAP / f"{key}__equity.csv").set_index("date")
    tr = read_csv_any(SNAP / f"{key}__trades.csv")
    for _, t in tr.iloc[:3].iterrows():
        e, x = str(t["entry_date"]), str(t["exit_date"])
        if e not in eq.index or x not in eq.index:
            continue
        o_e, c_x, o_x = float(eq.loc[e, "open"]), float(eq.loc[x, "close"]), float(eq.loc[x, "open"])
        d = int(t["direction"])
        exp_entry = o_e + d * SLIP
        reason = str(t["reason"])
        exp_exit = (o_x - d * SLIP) if reason in ("signal_exit", "margin_call") else (c_x - d * SLIP)
        exp_fee = FEE_RATE * exp_entry * MULT + FEE_RATE * exp_exit * MULT
        exp_pnl = (exp_exit - exp_entry) * MULT * d - exp_fee
        manual.append({
            "model": key, "direction": d, "entry_date": e, "exit_date": x, "reason": reason,
            "csv_entry_price": float(t["entry_price"]), "expected_entry(open+slippage)": round(exp_entry, 4),
            "csv_exit_price": float(t["exit_price"]), "expected_exit": round(exp_exit, 4),
            "csv_pnl": float(t["pnl"]), "expected_pnl": round(exp_pnl, 4),
            "pnl_diff": round(float(t["pnl"]) - exp_pnl, 4),
            "csv_fees": float(t["fees"]), "expected_fees": round(exp_fee, 4),
            "entry_ok": abs(float(t["entry_price"]) - exp_entry) < 0.011,
            "exit_ok": abs(float(t["exit_price"]) - exp_exit) < 0.011,
            "pnl_ok": abs(float(t["pnl"]) - exp_pnl) < 0.06,
        })
res["manual_trades"] = manual

# ---------------------------------------------------------------- README 表格核对
README_OOS = {
    "trend": (0.003, -0.124, 0.08, 0.03, 19, 0.368, 1.38),
    "swing": (0.034, -0.116, 0.55, 0.29, 29, 0.483, 1.69),
    "oscillation": (-0.001, -0.024, -0.03, -0.04, 17, 0.529, 0.95),
    "ml_svm": (-0.017, -0.248, -0.13, -0.07, 53, 0.491, 0.91),
    "ml_lstm": (-0.019, -0.197, -0.21, -0.10, 40, 0.475, 0.81),
    "ml_gbdt": (-0.009, -0.167, -0.08, -0.06, 89, 0.517, 0.91),
    "ml_rf": (-0.005, -0.114, -0.04, -0.04, 29, 0.483, 0.98),
    "ensemble": (0.026, -0.085, 0.51, 0.31, 23, 0.478, 1.89),
}
README_IS = {
    "trend": (0.038, -0.062, 0.72, 0.61, 13, 0.615, 2.19),
    "swing": (0.020, -0.079, 0.40, 0.26, 27, 0.407, 1.39),
    "oscillation": (0.008, -0.013, 0.68, 0.56, 11, 0.545, 2.59),
    "ml_svm": (0.034, -0.123, 0.56, 0.27, 25, 0.800, 1.66),
    "ml_lstm": (0.011, -0.124, 0.22, 0.09, 16, 0.875, 1.42),
    "ml_gbdt": (0.052, -0.082, 0.94, 0.64, 46, 0.609, 2.48),
    "ml_rf": (0.038, -0.067, 0.83, 0.57, 15, 0.867, 4.17),
    "ensemble": (0.010, -0.068, 0.25, 0.14, 26, 0.346, 1.10),
}
readme_cmp = {}
for pname, table in (("样本外", README_OOS), ("样本内", README_IS)):
    for key, exp in table.items():
        m = metrics_all["models"][key]["periods"][pname]
        got = (m["ann"], m["mdd"], m["sharpe"], m["calmar"], m["trades"], m["win_rate"], m["profit_factor"])
        readme_cmp.setdefault(key, {})[pname] = {
            "readme": exp,
            "metrics": tuple(round(x, 4) if isinstance(x, float) else x for x in got),
            "ok_ann": abs(got[0] - exp[0]) <= 0.0006,
            "ok_mdd": abs(got[1] - exp[1]) <= 0.0006,
            "ok_sharpe": abs(got[2] - exp[2]) <= 0.006,
            "ok_calmar": abs(got[3] - exp[3]) <= 0.006,
            "ok_trades": got[4] == exp[4],
            "ok_win": abs(got[5] - exp[5]) <= 0.0006,
            "ok_pf": abs(got[6] - exp[6]) <= 0.006,
            "fails": [],
        }
        c = readme_cmp[key][pname]
        c["fails"] = [k for k, v in c.items() if k.startswith("ok_") and not v]
res["readme_table_compare"] = readme_cmp
res["readme_all_ok"] = all(not c["fails"] for row in readme_cmp.values() for c in row.values())
ens_all = metrics_all["models"]["ensemble"]["periods"]["全样本"]
res["readme_fullsample_ensemble"] = {
    "readme": {"ann": 0.018, "mdd": -0.085, "sharpe": 0.39, "calmar": 0.21, "trades": 49, "exposure": 0.25},
    "metrics": {"ann": ens_all["ann"], "mdd": ens_all["mdd"], "sharpe": ens_all["sharpe"],
                "calmar": ens_all["calmar"], "trades": ens_all["trades"], "exposure": ens_all["exposure"]},
}
bh = json.loads((SNAP / "buy_and_hold.json").read_text(encoding="utf-8"))
res["buy_and_hold"] = bh["periods"]["样本外"]

# ---------------------------------------------------------------- 汇总
fails = []
for key, e in model_rows.items():
    for pname, row in e["metrics_compare"].items():
        for f in row["_fail_fields"]:
            fails.append({"model": key, "period": pname, "field": f, **row[f]})
res["metric_mismatches"] = fails
res["readme_fails"] = {k: {p: c["fails"] for p, c in row.items() if c["fails"]}
                       for k, row in readme_cmp.items() if any(c["fails"] for c in row.values())}
res["manual_trades_all_ok"] = all(t["entry_ok"] and t["exit_ok"] and t["pnl_ok"] for t in manual)
res["eod_close_ok"] = all(e["eod_close_present"] for e in model_rows.values())
res["accounting_identity"] = {
    k: {"err": v["equity_vs_trade_pnl_err"], "tol": v["equity_identity_tol"], "ok": v["equity_identity_ok"]}
    for k, v in model_rows.items()
}
res["accounting_identity_all_ok"] = all(v["equity_identity_ok"] for v in model_rows.values())
res["last_position_zero_all"] = all(v["last_row_position_zero"] for v in model_rows.values())

(OUT / "backtest_audit.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print("\n==== SUMMARY ====")
print("metric mismatches:", len(fails))
print("readme tables OK:", res["readme_all_ok"], res["readme_fails"])
print("manual trades OK:", res["manual_trades_all_ok"])
print("eod close OK:", res["eod_close_ok"], "| last position zero:", res["last_position_zero_all"])
print("accounting identity:", res["accounting_identity"], "all_ok:", res["accounting_identity_all_ok"])
print("position_ne_target rows:", {k: v["position_ne_target_rows"] for k, v in model_rows.items()})
print("mtm resid max:", {k: v["mtm_resid_max"] for k, v in model_rows.items()})
print("written:", OUT / "backtest_audit.json")

