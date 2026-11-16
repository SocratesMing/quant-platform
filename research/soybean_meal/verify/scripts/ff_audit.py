# -*- coding: utf-8 -*-
"""未来函数审计（核心）：
A. 缓存/指纹信息（含指纹不含价格数值的碰撞演示）；
B. 全量重跑所有模型 + 重跑回测，与落盘结果快照比对（可复现性）；
C. T+1 执行审计（用重算的模型 target 与落盘 position 对照）；
D. 特征/标签因果性：截断后特征重叠区间是否完全一致、标签构造是否正确；
E. walk-forward 训练/预测索引不变量：max(train_idx) <= min(pred_idx) - horizon - embargo；
F. 标准化器只用训练集拟合（instrument StandardScaler）；
G. 截断重算：多个 cutoff 下前 20 个交易日的 target/score 与全量结果是否一致（另含全区间）。

ML 统一写 verify/tmp_mlcache，不污染 data/cache。
输出 verify/output/ff_audit.json + verify/output/rerun/*.csv
"""
from __future__ import annotations

import importlib
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import sm.ml_features as MF  # noqa: E402
from sm.config import load_config  # noqa: E402
from sm.data import load_all  # noqa: E402
from sm.backtest import FuturesSpec, run_backtest  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
from sm.ensemble import EnsembleModel  # noqa: E402
from sm.indicators import atr_pct  # noqa: E402
from sm.ml_features import build_labels, build_features  # noqa: E402

OUT = ROOT / "verify" / "output"
TMP = ROOT / "verify" / "tmp_mlcache"
BASE = ROOT / "verify" / "baseline"
OUT.mkdir(parents=True, exist_ok=True)
TMP.mkdir(parents=True, exist_ok=True)
BASE.mkdir(parents=True, exist_ok=True)

res: dict = {}
res["started_at"] = pd.Timestamp.now(tz="Asia/Shanghai").isoformat()
ML_KEYS = ["ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]
RULE_KEYS = ["trend", "swing", "oscillation"]
ALL_KEYS = RULE_KEYS + ML_KEYS


def rec(k, v):
    res[k] = v
    print(f"[{k}] {json.dumps(v, ensure_ascii=False, default=str)[:900]}")


# ---------------------------------------------------------------- 快照落盘结果（防并发写）
BT_SNAP = BASE / "bt_snapshot"
BT_SNAP.mkdir(exist_ok=True)
for k in ALL_KEYS:
    for fn in ("equity.csv", "trades.csv", "metrics.json"):
        src = ROOT / "output" / "backtest" / k / fn
        if src.exists():
            shutil.copy2(src, BT_SNAP / f"{k}__{fn}")
res["bt_snapshot_time"] = pd.Timestamp.now(tz="Asia/Shanghai").isoformat()
res["bt_snapshot_files"] = len(list(BT_SNAP.glob("*")))

# ---------------------------------------------------------------- 数据（用主连快照）
SNAP_DATA = BASE / "M_continuous_snapshot.csv"
if not SNAP_DATA.exists():
    shutil.copy2(ROOT / "data" / "raw" / "M_continuous.csv", SNAP_DATA)
from sm.continuous import load_continuous  # noqa: E402
df = load_continuous(SNAP_DATA)
rec("daily_rows", len(df))
rec("daily_range", [str(df["date"].iloc[0]), str(df["date"].iloc[-1])])
rec("data_hash", __import__("hashlib").sha1(
    pd.util.hash_pandas_object(df[["date", "open", "high", "low", "close"]]).values.tobytes()).hexdigest()[:16])

cfg = load_config()
cross = MF.load_cross()
rec("cross_fingerprint", MF.cross_fingerprint(cross))

_orig_cache_path = MF.cache_path


def _tmp_cache_path(key, cache_dir=None):
    d = Path(cache_dir) if cache_dir else TMP
    return d / f"preds_{key}.parquet"


MF.cache_path = _tmp_cache_path

models, warns = build_models(cfg, include_ensemble=False)
rec("registry_warnings", warns)

# ---------------------------------------------------------------- A. 现有 data/cache 指纹
cache_info = {}
expected_fp = {}
for k in ML_KEYS:
    m = models[k]
    expected_fp[k] = MF.data_fingerprint(df, m.params, cross)
    p = ROOT / "data" / "cache" / f"preds_{k}.parquet"
    if p.exists():
        try:
            c = pd.read_parquet(p)
            cache_info[k] = {
                "rows": int(len(c)), "range": [str(c["date"].iloc[0]), str(c["date"].iloc[-1])],
                "stored_fingerprint": sorted(set(c["fingerprint"].astype(str))),
                "mtime": pd.Timestamp(p.stat().st_mtime, unit="s", tz="Asia/Shanghai").isoformat(),
                "matches_expected": sorted(set(c["fingerprint"].astype(str))) == [expected_fp[k]],
            }
        except Exception as exc:  # noqa: BLE001
            cache_info[k] = {"error": str(exc)}
    else:
        cache_info[k] = {"exists": False}
rec("existing_cache", cache_info)
rec("expected_fingerprint_full_daily", expected_fp)

# 指纹碰撞演示：只改价格数值（行数/日期/参数都不变）指纹是否变化
df_mod = df.copy()
df_mod.loc[len(df_mod) // 2:, ["open", "high", "low", "close"]] *= 1.10
rec("fingerprint_ignores_price_values", {
    "original": MF.data_fingerprint(df, models["ml_svm"].params, cross),
    "prices_modified_same_rows_dates": MF.data_fingerprint(df_mod, models["ml_svm"].params, cross),
    "collision": MF.data_fingerprint(df, models["ml_svm"].params, cross)
    == MF.data_fingerprint(df_mod, models["ml_svm"].params, cross),
})

# ---------------------------------------------------------------- B. 全量重跑所有模型
spec = FuturesSpec.from_config(cfg)
t_start = time.time()
full_out = {}
timing = {}
for k, m in models.items():
    t0 = time.time()
    full_out[k] = m.run(df)
    timing[k] = round(time.time() - t0, 2)
t0 = time.time()
ens = build_models(cfg, include_ensemble=True)[0]["ensemble"]
full_out["ensemble"] = ens.run(df)
timing["ensemble"] = round(time.time() - t0, 2)
rec("model_full_run_seconds", timing)

rerun_dir = OUT / "rerun"
rerun_dir.mkdir(exist_ok=True)
repro = {}
for k in ALL_KEYS:
    out = full_out[k]
    r = run_backtest(df, out["target"], spec, name=k)
    d = rerun_dir / k
    d.mkdir(exist_ok=True)
    r.daily[["date", "open", "high", "low", "close", "target", "position", "equity", "peak", "drawdown"]].to_csv(
        d / "equity_rerun.csv", index=False, encoding="utf-8-sig", float_format="%.4f")
    r.trades.to_csv(d / "trades_rerun.csv", index=False, encoding="utf-8-sig")
    old_eq = pd.read_csv(BT_SNAP / f"{k}__equity.csv")
    old_tr = pd.read_csv(BT_SNAP / f"{k}__trades.csv")
    same_pos = bool(np.array_equal(old_eq["position"].to_numpy(int), r.daily["position"].to_numpy(int)))
    same_tgt = bool(np.array_equal(old_eq["target"].to_numpy(int), r.daily["target"].to_numpy(int)))
    eq_diff = float(np.max(np.abs(old_eq["equity"].to_numpy(float) - r.daily["equity"].to_numpy(float))))
    tr_match = int(len(old_tr)) == int(len(r.trades))
    pnl_diff = (float(np.max(np.abs(np.sort(old_tr["pnl"].to_numpy(float))
                                   - np.sort(r.trades["pnl"].to_numpy(float))))) if tr_match and len(old_tr) else None)
    repro[k] = {
        "position_identical": same_pos, "target_identical": same_tgt,
        "max_abs_equity_diff": round(eq_diff, 6),
        "trades_count_old": int(len(old_tr)), "trades_count_rerun": int(len(r.trades)),
        "trades_match": tr_match, "max_abs_pnl_diff_sorted": pnl_diff,
        "skipped_entries": int(r.skipped_entries), "margin_calls": int(r.margin_calls),
    }
rec("backtest_reproducibility", repro)

# ---------------------------------------------------------------- C. T+1 执行审计
t1 = {}
for k in ALL_KEYS:
    tgt = np.asarray(full_out[k]["target"], dtype=int)
    old = pd.read_csv(BT_SNAP / f"{k}__equity.csv")
    pos = old["position"].to_numpy(int)
    n = min(len(tgt), len(pos))
    same_day_exec = 0
    deviations = 0
    examples = []
    executions = 0
    for i in range(1, n):
        desired = int(tgt[i - 1])   # T-1 收盘信号 → T 开盘执行
        if pos[i] != pos[i - 1]:
            executions += 1
            if pos[i] != desired:
                if pos[i] == int(tgt[i]) and pos[i] != 0:
                    same_day_exec += 1
                    if len(examples) < 5:
                        examples.append({"date": str(old["date"].iloc[i]),
                                         "prev_target": desired, "executed": int(pos[i])})
                else:
                    deviations += 1
                    if len(examples) < 8:
                        examples.append({"date": str(old["date"].iloc[i]),
                                         "prev_target": desired, "executed": int(pos[i]), "kind": "skip_or_flat"})
    t1[k] = {"rows": n, "executions": executions,
             "same_day_execution_violations": same_day_exec,
             "other_execution_deviations": deviations,
             "skipped_entries_rerun": recomputed_skips if False else None,
             "examples": examples}
    t1[k].pop("skipped_entries_rerun", None)
rec("t1_audit", t1)

# ---------------------------------------------------------------- E. walk-forward 不变量
inv: dict = {}
for k in ML_KEYS:
    m = build_models(cfg, include_ensemble=False)[0][k]
    m.params = dict(m.params)
    m.params["use_cache"] = False
    recs = []
    orig = m._fit_predict

    def make_wrapper(orig_fp, store):
        def wrapper(X, y, train_idx, pred_idx):
            tr = np.asarray(train_idx)
            pr = np.asarray(pred_idx)
            store.append({
                "n_rows": int(len(X)), "n_train": int(len(tr)), "n_pred": int(len(pr)),
                "max_train_idx": int(tr.max()), "min_pred_idx": int(pr.min()),
                "train_feature_finite": bool(np.isfinite(X[tr]).all()),
                "pred_feature_finite": bool(np.isfinite(X[pr]).all()),
            })
            return orig_fp(X, y, train_idx, pred_idx)
        return wrapper

    m._fit_predict = make_wrapper(orig, recs)
    m.run(df)
    h = int(m.params["horizon"])
    e = int(m.params["embargo"])
    violations = [x for x in recs if x["max_train_idx"] > x["min_pred_idx"] - h - e]
    inv[k] = {
        "chunks": len(recs), "horizon": h, "embargo": e,
        "violations": len(violations),
        "first_chunk": recs[0] if recs else None,
        "last_chunk": recs[-1] if recs else None,
        "all_features_finite": all(x["train_feature_finite"] and x["pred_feature_finite"] for x in recs),
        "retrain_days": int(m.params.get("retrain_days", 0)),
    }
rec("walk_forward_invariants", inv)

# ---------------------------------------------------------------- F. 标准化器
scaler_chk = {}
for modname, clsname in (("sm.models.ml_svm", "svm"), ("sm.models.ml_lstm", "lstm")):
    mod = importlib.import_module(modname)
    orig_cls = mod.StandardScaler
    records = []

    class RecordingScaler(orig_cls):  # type: ignore[misc, valid-type]
        def fit(self, X, y=None, sample_weight=None):  # noqa: N803
            arr = np.asarray(X, dtype="float64")
            records.append({"n_samples": int(arr.shape[0]), "mean": arr.mean(axis=0).copy()})
            return super().fit(X, y, sample_weight=sample_weight) if sample_weight is not None else super().fit(X, y)

    mod.StandardScaler = RecordingScaler
    try:
        m = build_models(cfg, include_ensemble=False)[0][f"ml_{clsname}"]
        m.params = dict(m.params)
        m.params["use_cache"] = False
        idx_records = []
        orig_fp = m._fit_predict

        def make_wrapper2(orig_fp, store):
            def wrapper(X, y, train_idx, pred_idx):
                store.append((np.asarray(train_idx), np.asarray(X, dtype="float64")))
                return orig_fp(X, y, train_idx, pred_idx)
            return wrapper

        m._fit_predict = make_wrapper2(orig_fp, idx_records)
        m.run(df)
    finally:
        mod.StandardScaler = orig_cls
    pairs = []
    for fitrec, (tr_idx, X) in zip(records, idx_records):
        exp_mean = X[tr_idx].mean(axis=0)
        pairs.append({
            "fit_n_samples": fitrec["n_samples"], "train_idx_len": int(len(tr_idx)),
            "n_match": fitrec["n_samples"] == len(tr_idx),
            "max_mean_diff": float(np.max(np.abs(fitrec["mean"] - exp_mean))),
        })
    scaler_chk[clsname] = {"fits": len(pairs),
                           "all_train_only": all(p["n_match"] and p["max_mean_diff"] < 1e-9 for p in pairs),
                           "sample": pairs[:2] + pairs[-2:] if len(pairs) > 4 else pairs}
rec("scaler_fit_audit", scaler_chk)

# ---------------------------------------------------------------- D. 标签构造核对
lab = build_labels(df, 5, 0.004)
close = pd.to_numeric(df["close"], errors="coerce").to_numpy(float)
high = pd.to_numeric(df["high"], errors="coerce").to_numpy(float)
low = pd.to_numeric(df["low"], errors="coerce").to_numpy(float)
h = 5
fwd = np.full(len(df), np.nan)
fwd[:-h] = close[h:] / close[:-h] - 1.0
atr_p = atr_pct(high, low, close, 14)
ref = pd.Series(atr_p).rolling(250, min_periods=60).median().to_numpy()
scale = np.where(np.isfinite(ref) & np.isfinite(atr_p) & (atr_p > 1e-12), ref / atr_p, 1.0)
scale = np.where(np.isfinite(scale) & (scale > 0), scale, 1.0)
norm = fwd * scale
exp_lab = np.zeros(len(df))
exp_lab[np.isfinite(norm) & (norm >= 0.004)] = 1
exp_lab[np.isfinite(norm) & (norm <= -0.004)] = -1
exp_lab[~np.isfinite(fwd)] = np.nan
got = lab.to_numpy(float)
valid = np.isfinite(got) & np.isfinite(exp_lab)
rec("label_formula_check", {
    "n": int(len(df)), "n_valid": int(valid.sum()),
    "mismatch": int((got[valid] != exp_lab[valid]).sum()),
    "last_h_nan": bool(np.isnan(got[-5:]).all()),
    "last_label_index": int(np.where(np.isfinite(got))[0].max()),
    "label_counts": {int(v): int((got == v).sum()) for v in (-1, 0, 1)},
})

# ---------------------------------------------------------------- D2. 特征因果性
cutoffs = ["2022-06-30", "2024-01-31", "2026-06-30"]
feats_full = build_features(df, cross)
feat_check = {}
for cut in cutoffs:
    dft = df[df["date"] <= cut].reset_index(drop=True)
    feats_t = build_features(dft, cross)
    k = len(dft)
    a = np.nan_to_num(feats_full.iloc[:k].to_numpy(float), nan=9e9)
    b = np.nan_to_num(feats_t.to_numpy(float), nan=9e9)
    diff = np.abs(a - b)
    feat_check[cut] = {"rows": k, "cells": int(diff.size),
                       "mismatch_cells": int((diff > 1e-9).sum()),
                       "max_diff": float(diff.max()) if diff.size else None}
rec("feature_causality", feat_check)

# ---------------------------------------------------------------- G. 截断重算
trunc = {}
ens_rule = EnsembleModel(
    models={k: models[k] for k in RULE_KEYS},
    trend_weights={k: float(cfg["ensemble"]["trend_weights"].get(k, 0.0)) for k in RULE_KEYS},
    range_weights={k: float(cfg["ensemble"]["range_weights"].get(k, 0.0)) for k in RULE_KEYS},
    params={"enter_threshold": float(cfg["ensemble"]["enter_threshold"]),
            "min_agree": int(cfg["ensemble"]["min_agree"]),
            "adx_trend": float(cfg["ensemble"]["adx_trend"])},
)
ens_rule_out = ens_rule.run(df)
rec("ensemble_ml_weight0_equivalence", {
    "target_diff": int((full_out["ensemble"]["target"].to_numpy(int)
                        != ens_rule_out["target"].to_numpy(int)).sum()),
    "score_max_diff": float(np.max(np.abs(full_out["ensemble"]["score"].to_numpy(float)
                                          - ens_rule_out["score"].to_numpy(float)))),
})

for cut in cutoffs:
    dft = df[df["date"] <= cut].reset_index(drop=True)
    cut_dates = dft["date"].astype(str).tolist()
    last20 = set(cut_dates[-20:])
    entry = {"cutoff": cut, "trunc_rows": len(dft), "n_window_dates": len(last20)}
    for k in RULE_KEYS:
        full_k = full_out[k]
        t_k = models[k].run(dft)
        a = full_k[full_k["date"].astype(str).isin(last20)].reset_index(drop=True)
        b = t_k[t_k["date"].astype(str).isin(last20)].reset_index(drop=True)
        same_dates = list(a["date"].astype(str)) == list(b["date"].astype(str))
        entry[k] = {
            "same_dates": same_dates,
            "target_mismatch": int((a["target"].to_numpy(int) != b["target"].to_numpy(int)).sum()) if same_dates else None,
            "score_max_diff": float(np.max(np.abs(a["score"].to_numpy(float) - b["score"].to_numpy(float)))) if same_dates else None,
            "reason_mismatch": int((a["reason"].astype(str) != b["reason"].astype(str)).sum()) if same_dates else None,
        }
    full_e = full_out["ensemble"]
    a = full_e[full_e["date"].astype(str).isin(last20)].reset_index(drop=True)
    t_e = ens_rule.run(dft)
    b = t_e[t_e["date"].astype(str).isin(last20)].reset_index(drop=True)
    entry["ensemble"] = {
        "same_dates": list(a["date"].astype(str)) == list(b["date"].astype(str)),
        "target_mismatch": int((a["target"].to_numpy(int) != b["target"].to_numpy(int)).sum()),
        "score_max_diff": float(np.max(np.abs(a["score"].to_numpy(float) - b["score"].to_numpy(float)))),
    }
    for k in ML_KEYS:
        t_k = models[k].run(dft)
        merged = full_out[k].merge(t_k, on="date", suffixes=("_full", "_trunc"))
        merged = merged[merged["date"].astype(str).isin(last20)]
        entry[k] = {
            "n_common": int(len(merged)),
            "target_mismatch": int((merged["target_full"].to_numpy(int) != merged["target_trunc"].to_numpy(int)).sum()),
            "score_max_diff": float(np.max(np.abs(merged["score_full"].to_numpy(float)
                                                  - merged["score_trunc"].to_numpy(float)))) if len(merged) else None,
        }
    trunc[cut] = entry
    rec(f"truncation_{cut}", entry)

trunc_full = {}
for cut in cutoffs:
    dft = df[df["date"] <= cut].reset_index(drop=True)
    entry = {}
    for k in RULE_KEYS:
        t_k = models[k].run(dft)
        merged = full_out[k].merge(t_k, on="date", suffixes=("_full", "_trunc"))
        entry[k] = {"n": int(len(merged)),
                    "target_mismatch": int((merged["target_full"].to_numpy(int) != merged["target_trunc"].to_numpy(int)).sum()),
                    "score_max_diff": float(np.max(np.abs(merged["score_full"] - merged["score_trunc"]))) if len(merged) else None}
    t_e = ens_rule.run(dft)
    merged = full_out["ensemble"].merge(t_e, on="date", suffixes=("_full", "_trunc"))
    entry["ensemble"] = {"n": int(len(merged)),
                         "target_mismatch": int((merged["target_full"].to_numpy(int) != merged["target_trunc"].to_numpy(int)).sum()),
                         "score_max_diff": float(np.max(np.abs(merged["score_full"] - merged["score_trunc"]))) if len(merged) else None}
    for k in ML_KEYS:
        t_k = models[k].run(dft)
        merged = full_out[k].merge(t_k, on="date", suffixes=("_full", "_trunc"))
        entry[k] = {"n": int(len(merged)),
                    "target_mismatch": int((merged["target_full"].to_numpy(int) != merged["target_trunc"].to_numpy(int)).sum()),
                    "score_max_diff": float(np.max(np.abs(merged["score_full"] - merged["score_trunc"]))) if len(merged) else None}
    trunc_full[cut] = entry
rec("truncation_full_overlap", trunc_full)

res["_elapsed_sec"] = round(time.time() - t_start, 1)
res["_finished_at"] = pd.Timestamp.now(tz="Asia/Shanghai").isoformat()
(OUT / "ff_audit.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print("\n==== SUMMARY ====")
print("truncation last20 mismatches:",
      {c: {k: v.get("target_mismatch") for k, v in e.items() if k != "cutoff"} for c, e in trunc.items()})
print("walkforward violations:", {k: v["violations"] for k, v in inv.items()})
print("scaler train-only:", {k: v["all_train_only"] for k, v in scaler_chk.items()})
print("label mismatch:", res["label_formula_check"]["mismatch"])
print("written:", OUT / "ff_audit.json")
