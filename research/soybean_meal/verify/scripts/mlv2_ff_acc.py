# -*- coding: utf-8 -*-
"""ML v2 针对性复验：准确率独立复算 + 训练隔离不变量 + 截断重算（ML+ensemble）+ LSTM 确定性。

- 独立实现 walk-forward（复用生产模型 _fit_predict，但循环/指标/状态机全部在本脚本重写）；
- 复算 val(2021-02-18~2022-12-31) / OOS(2023-01-02~) 方向命中率、三分类准确率、平衡准确率、覆盖度；
- 仪器化记录 walk-forward 训练/预测索引，检查 max(train_idx) <= min(pred_idx) - horizon - embargo(=16)；
- 把 probs→score→target 与生产缓存 target 比对，确认复算路径与生产一致；
- 3 个截断日重算 ML target 与全量一致性；ensemble 用规则子模型做截断（ML 权重 0）；
- LSTM 在 2022-06-30 截断上重复跑两次，验证确定性。
输出 verify/output/mlv2_ff_acc.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import sm.ml_features as MF  # noqa: E402
from sm.config import load_config  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
from sm.ensemble import EnsembleModel  # noqa: E402
import tune_ml  # noqa: E402

OUT = ROOT / "verify" / "output"
TMP = ROOT / "verify" / "tmp_mlcache_v2"
TMP.mkdir(parents=True, exist_ok=True)
res: dict = {}
ML_KEYS = ["ml_svm", "ml_gbdt", "ml_rf", "ml_lstm"]
TUNE_START, TUNE_END, OOS_START = "2021-02-18", "2022-12-31", "2023-01-02"


def rec(k, v):
    res[k] = v
    print(f"[{k}] {json.dumps(v, ensure_ascii=False, default=str)[:900]}")


# 说明：wf_run 直接调用模型 _fit_predict（不经过 ml_targets），因此不会读写 data/cache；
# 生产路径 m.run(df) 正常使用缓存（v2 已重生成），无需 patch 缓存目录。
cfg = load_config()
df = load_continuous(ROOT / "data/raw/M_continuous.csv")
cross = MF.load_cross()
models_all, warns = build_models(cfg, include_ensemble=False)
rec("data", {"rows": len(df), "range": [str(df["date"].iloc[0]), str(df["date"].iloc[-1])], "warnings": warns})
feats = MF.build_features(df, cross)
dates_all = df["date"].astype(str).to_numpy()


# ---------------------------------------------------------------- 指标实现（独立于 scripts/tune_ml.py）
def acc_metrics(probs: np.ndarray, labels: np.ndarray, dates: np.ndarray, start: str, end: str) -> dict:
    mask = np.isfinite(probs).all(axis=1) & np.isfinite(labels) & (dates >= start) & (dates <= end)
    n = int(mask.sum())
    if n < 30:
        return {"n": n}
    y = labels[mask].astype(int)
    p = probs[mask]
    pred = p.argmax(axis=1) - 1
    acc = float((pred == y).mean())
    recalls = [float((pred[y == c] == c).mean()) for c in (-1, 0, 1) if (y == c).sum() > 0]
    bal = float(np.mean(recalls)) if recalls else 0.0
    dm = (pred != 0) & (y != 0)
    dir_acc = float((pred[dm] == y[dm]).mean()) if dm.sum() >= 20 else float("nan")
    return {
        "n": n, "acc_3class": round(acc, 6), "balanced_acc": round(bal, 6),
        "directional_acc": None if np.isnan(dir_acc) else round(dir_acc, 6),
        "coverage": round(float((pred != 0).mean()), 6),
        "flat_recall": round(float((pred[y == 0] == 0).mean()), 6) if (y == 0).sum() else None,
    }


def scores_and_targets(probs: np.ndarray, pred_mask: np.ndarray, params: dict) -> tuple[np.ndarray, np.ndarray]:
    scores = np.where(pred_mask, probs[:, 2] - probs[:, 0], np.nan)
    pm = float(params.get("prob_min", 0.0) or 0.0)
    if pm > 0:
        mx = np.full(len(probs), np.nan)
        mx[pred_mask] = np.nanmax(probs[pred_mask], axis=1)
        scores = np.where(pred_mask & (mx < pm), 0.0, scores)
    targets = MF.targets_from_scores(scores, params)
    return scores, targets


def wf_run(model, dft: pd.DataFrame, feats_t: pd.DataFrame, params: dict) -> dict:
    cols = tune_ml.subset_columns(feats_t, params.get("feature_subset"))
    X = feats_t[cols].to_numpy(dtype="float64")
    y = MF.build_labels(dft, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
    recs = []
    orig_fp = model._fit_predict

    def wrapper(Xr, yr, train_idx, pred_idx):
        tr = np.asarray(train_idx)
        pr = np.asarray(pred_idx)
        recs.append({"max_train": int(tr.max()), "min_pred": int(pr.min()),
                     "n_train": int(len(tr)), "n_pred": int(len(pr))})
        return orig_fp(Xr, yr, train_idx, pred_idx)

    model._fit_predict = wrapper
    t0 = time.time()
    probs, pred_mask, n_chunks = tune_ml.run_walk_forward(model, dft, X, y, params)
    scores, targets = scores_and_targets(probs, pred_mask, params)
    return {"probs": probs, "pred_mask": pred_mask, "scores": scores, "targets": targets,
            "labels": y, "cols": cols, "chunks": n_chunks, "elapsed": round(time.time() - t0, 1),
            "fit_records": recs}


# ---------------------------------------------------------------- 1) 4 模型全量 walk-forward 复算
full = {}
full_arr = {}
for key in ML_KEYS:
    m = models_all[key]
    _ = m.run(df)  # 生产路径（缓存）target，用于比对
    params = dict(m.params)
    r = wf_run(m, df, feats, params)
    full_arr[key] = r
    recs = r["fit_records"]
    h, e = int(params["horizon"]), int(params["embargo"])
    violations = [x for x in recs if x["max_train"] > x["min_pred"] - h - e]
    val = acc_metrics(r["probs"], r["labels"], dates_all, TUNE_START, TUNE_END)
    oos = acc_metrics(r["probs"], r["labels"], dates_all, OOS_START, "2099-12-31")
    # 与生产缓存 target 比对（缺失预测行两边都应为 0）
    prod = m.run(df)
    prod_targets = np.asarray(prod["target"], dtype=int)
    eq_targets = int((prod_targets != r["targets"]).sum())
    full[key] = {
        "params": {k: params[k] for k in ("horizon", "threshold", "train_window", "embargo", "retrain_days")},
        "cols": len(r["cols"]), "chunks": r["chunks"], "elapsed_sec": r["elapsed"],
        "val": val, "oos": oos,
        "isolation": {"violations": len(violations), "h+e": h + e,
                      "first": recs[0] if recs else None, "last": recs[-1] if recs else None},
        "target_mismatch_vs_production": eq_targets,
        "pred_rows": int(r["pred_mask"].sum()),
        "score_max_diff_vs_production": float(np.nanmax(np.abs(
            np.where(r["pred_mask"], r["scores"], 0.0) - np.asarray(prod["score"], dtype=float)))) if r["pred_mask"].any() else None,
    }
    rec(f"full_{key}", {k: full[key][k] for k in ("val", "oos", "chunks", "elapsed_sec",
                                                   "isolation", "target_mismatch_vs_production",
                                                   "score_max_diff_vs_production")})

# ---------------------------------------------------------------- 2) 报告数字比对
REPORT2 = {  # (val_dir_before, val_dir_after, val_acc_before, val_acc_after, val_bal_before, val_bal_after, val_cov_before, val_cov_after,
             #  oos_dir_before, oos_dir_after, oos_acc_before, oos_acc_after, oos_bal_before, oos_bal_after, oos_cov_before, oos_cov_after)
    "ml_svm": (57.6, 59.7, 50.3, 56.0, 34.9, 32.1, 100.0, 100.0, 47.8, 47.8, 41.4, 45.2, 32.1, 31.9, 99.8, 100.0),
    "ml_gbdt": (58.5, 63.4, 51.0, 59.5, 37.3, 39.4, 96.9, 100.0, 47.3, 52.5, 40.7, 49.6, 31.5, 35.0, 99.0, 100.0),
    "ml_rf": (56.1, 59.2, 49.0, 55.5, 33.7, 32.5, 100.0, 100.0, 53.6, 51.0, 46.4, 48.2, 35.7, 34.0, 100.0, 100.0),
    "ml_lstm": (52.8, 51.0, 39.5, 43.2, 34.3, 38.1, 86.3, 86.7, 48.5, 55.2, 37.3, 45.9, 34.4, 35.8, 80.3, 86.7),
}
cmp = {}
for key, ex in REPORT2.items():
    v, o = full[key]["val"], full[key]["oos"]
    got = [(v.get("directional_acc") or 0) * 100, (o.get("directional_acc") or 0) * 100,
           v["acc_3class"] * 100, o["acc_3class"] * 100,
           v["balanced_acc"] * 100, o["balanced_acc"] * 100,
           v["coverage"] * 100, o["coverage"] * 100]
    exp = [ex[0], ex[8], ex[2], ex[10], ex[4], ex[12], ex[6], ex[14]]  # after values only (v2)
    cmp[key] = {"got": [round(x, 2) for x in got], "report_v2": [round(x, 2) for x in exp],
                "max_abs_diff": round(max(abs(a - b) for a, b in zip(got, exp)), 3),
                "within_0.005": max(abs(a - b) for a, b in zip(got, exp)) <= 0.5}
res["accuracy_vs_report"] = cmp
res["accuracy_all_within_0.005"] = all(v["within_0.005"] for v in cmp.values())

# 报告 §1 平均值可否由 §2 推得
def pct(v):
    return float(str(v).replace("%", ""))


def parse_pairs(text):
    return [float(x) for x in text.replace("%", "").split("→")]


s2 = {
    "is_dir": [parse_pairs("57.6% → 59.7%"), parse_pairs("58.5% → 63.4%"),
               parse_pairs("56.1% → 59.2%"), parse_pairs("52.8% → 51.0%")],
    "oos_dir": [parse_pairs("47.8% → 47.8%"), parse_pairs("47.3% → 52.5%"),
                parse_pairs("53.6% → 51.0%"), parse_pairs("48.5% → 55.2%")],
    "oos_acc": [parse_pairs("41.4% → 45.2%"), parse_pairs("40.7% → 49.6%"),
                parse_pairs("46.4% → 48.2%"), parse_pairs("37.3% → 45.9%")],
}
avg = {k: (round(np.mean([x[0] for x in v]), 2), round(np.mean([x[1] for x in v]), 2)) for k, v in s2.items()}
res["report_section1_averages"] = {
    "computed_from_section2": {"is_dir": avg["is_dir"], "oos_dir": avg["oos_dir"], "oos_acc": avg["oos_acc"]},
    "report_section1": {"is_dir": (56.3, 58.3), "oos_dir": (49.3, 51.6), "oos_acc": (41.5, 47.2)},
    "match_within_0.05": all(abs(a - b) <= 0.05 for k in avg for a, b in
                             zip(avg[k], {"is_dir": (56.3, 58.3), "oos_dir": (49.3, 51.6),
                                          "oos_acc": (41.5, 47.2)}[k])),
}

# ---------------------------------------------------------------- 3) 截断重算（ML）
cutoffs = ["2022-06-30", "2024-01-31", "2026-06-30"]
trunc = {}
for cut in cutoffs:
    dft = df[df["date"] <= cut].reset_index(drop=True)
    feats_t = MF.build_features(dft, cross)
    dates_t = dft["date"].astype(str).to_numpy()
    entry = {}
    for key in ML_KEYS:
        m = tune_ml.MODEL_CLASSES[key](params=dict(models_all[key].params))
        m.params["use_cache"] = False
        r = wf_run(m, dft, feats_t, m.params)
        board = pd.DataFrame({"date": dates_t, "target_trunc": r["targets"],
                              "score_trunc": np.where(r["pred_mask"], r["scores"], 0.0)})
        merged = pd.DataFrame({"date": dates_all, "target_full": full_arr[key]["targets"],
                               "score_full": np.where(full_arr[key]["pred_mask"], full_arr[key]["scores"], 0.0)})
        merged = merged.merge(board, on="date")
        last20 = merged.tail(20)
        h, e = int(m.params["horizon"]), int(m.params["embargo"])
        viol = [x for x in r["fit_records"] if x["max_train"] > x["min_pred"] - h - e]
        entry[key] = {
            "rows_overlap": int(len(merged)),
            "target_mismatch_full": int((merged["target_full"] != merged["target_trunc"]).sum()),
            "target_mismatch_last20": int((last20["target_full"] != last20["target_trunc"]).sum()),
            "score_max_diff_full": float(np.max(np.abs(merged["score_full"] - merged["score_trunc"]))) if len(merged) else None,
            "isolation_violations": len(viol),
            "chunks": r["chunks"], "elapsed_sec": r["elapsed"],
        }
    trunc[cut] = entry
    rec(f"trunc_{cut}", entry)

# LSTM 确定性：2022-06-30 截断上连跑两次
dft = df[df["date"] <= "2022-06-30"].reset_index(drop=True)
feats_t = MF.build_features(dft, cross)
lstm_targets = []
for _ in range(2):
    m = build_models(cfg, include_ensemble=False)[0]["ml_lstm"]
    m.params = dict(m.params)
    m.params["use_cache"] = False
    r = wf_run(m, dft, feats_t, m.params)
    lstm_targets.append((r["targets"].copy(), r["probs"].copy()))
res["lstm_determinism"] = {
    "same_targets": bool(np.array_equal(lstm_targets[0][0], lstm_targets[1][0])),
    "max_prob_diff": float(np.nanmax(np.abs(lstm_targets[0][1] - lstm_targets[1][1]))),
    "target_dist": {int(v): int((lstm_targets[0][0] == v).sum()) for v in (-1, 0, 1)},
}

# ---------------------------------------------------------------- 4) ensemble 截断（规则三模型，ML 权重 0）
ens_all, _ = build_models(cfg, include_ensemble=True)
ens = ens_all["ensemble"]
ens_full = ens.run(df)
rule = {k: models_all[k] for k in ("trend", "swing", "oscillation")}
ens_rule = EnsembleModel(
    models=rule,
    trend_weights={k: float(cfg["ensemble"]["trend_weights"].get(k, 0.0)) for k in rule},
    range_weights={k: float(cfg["ensemble"]["range_weights"].get(k, 0.0)) for k in rule},
    params={"enter_threshold": float(cfg["ensemble"]["enter_threshold"]),
            "min_agree": int(cfg["ensemble"]["min_agree"]),
            "adx_trend": float(cfg["ensemble"]["adx_trend"])},
)
ens_rule_full = ens_rule.run(df)
ens_trunc = {"equivalence_full": {
    "target_diff": int((ens_full["target"].to_numpy(int) != ens_rule_full["target"].to_numpy(int)).sum()),
    "score_max_diff": float(np.max(np.abs(ens_full["score"].to_numpy(float) - ens_rule_full["score"].to_numpy(float)))),
}}
for cut in cutoffs:
    dft = df[df["date"] <= cut].reset_index(drop=True)
    t = ens_rule.run(dft)
    merged = ens_full.merge(t, on="date", suffixes=("_full", "_trunc"))
    last20 = merged[merged["date"].astype(str).isin(set(dft["date"].astype(str).tail(20)))].reset_index(drop=True)
    ens_trunc[cut] = {"rows": int(len(merged)),
                      "target_mismatch_full": int((merged["target_full"] != merged["target_trunc"]).sum()),
                      "target_mismatch_last20": int((last20["target_full"] != last20["target_trunc"]).sum()),
                      "score_max_diff": float(np.max(np.abs(merged["score_full"] - merged["score_trunc"])))}
rec("ensemble_trunc", ens_trunc)

# ---------------------------------------------------------------- 5) 报告 §3/§6 与生产 metrics 比对 + 生产缓存指纹
metrics = json.loads((ROOT / "output/backtest/metrics.json").read_text(encoding="utf-8"))
REPORT3 = {
    "ml_svm": (-4.3, -24.9, -0.37, 27, 40.7),
    "ml_gbdt": (1.2, -14.4, 0.20, 80, 52.5),
    "ml_rf": (-2.9, -16.1, -0.31, 53, 41.5),
    "ml_lstm": (4.0, -12.2, 0.56, 34, 55.9),
}
c3 = {}
for key, ex in REPORT3.items():
    p = metrics["models"][key]["periods"]["样本外"]
    got = (round(p["ann"] * 100, 1), round(p["mdd"] * 100, 1), round(p["sharpe"], 2), p["trades"],
           round(p["win_rate"] * 100, 1))
    c3[key] = {"got": got, "report": ex, "match": got == ex}
res["report3_trading_vs_metrics"] = {"models": c3, "all_match": all(v["match"] for v in c3.values())}

# 缓存指纹与当前数据/参数自洽（生产 daily df）
expected = {}
for key in ML_KEYS:
    p = MF.data_fingerprint(df, models_all[key].params, cross)
    path = ROOT / "data/cache" / f"preds_{key}.parquet"
    if path.exists():
        d = pd.read_parquet(path)
        stored = sorted(set(d["fingerprint"].astype(str)))
        expected[key] = {"rows": int(len(d)), "stored": stored, "expected": p, "match": stored == [p]}
    else:
        expected[key] = {"exists": False}
res["preds_cache_fingerprint"] = expected

res["_elapsed"] = None
print("DONE")
(OUT / "mlv2_ff_acc.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
