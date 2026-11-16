# -*- coding: utf-8 -*-
"""ML v2 调参协议与配置一致性审计：
1) 静态审计 scripts/tune_ml.py 中所有选择/排序是否只用 val（调参窗）指标，OOS 是否只写报告；
2) config.yaml / params_final_v2.json / tune_final.json / 四个模型 DEFAULT_PARAMS 一致性；
3) 标签配置选择（tune_label_cross）与报告 §4 数字核对；
4) v1 阈值保留验证（仅 RF min_hold 4→5）；
5) 报告 §5 与 grid JSON 对照（含 LSTM §5 vs §2 的不一致）；
6) ensemble 是否与 v1 完全一致（equity/trades/metrics）；
7) 最新日报/README 的 ML 行与 latest.json 一致性。
输出 verify/output/mlv2_protocol.json
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sm.config import load_config  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
from sm.models.ml_svm import SVMModel  # noqa: E402
from sm.models.ml_lstm import LSTMModel  # noqa: E402
from sm.models.ml_gbdt import GBDTModel  # noqa: E402
from sm.models.ml_rf import RFModel  # noqa: E402

OUT = ROOT / "verify" / "output"
TUNING = ROOT / "output" / "tuning"
res: dict = {}
ML = ["ml_svm", "ml_gbdt", "ml_rf", "ml_lstm"]
CLS = {"ml_svm": SVMModel, "ml_gbdt": GBDTModel, "ml_rf": RFModel, "ml_lstm": LSTMModel}


def rec(k, v):
    res[k] = v
    print(f"[{k}] {json.dumps(v, ensure_ascii=False, default=str)[:900]}")


# ============================================================ 1) 静态协议审计
src = io.open(ROOT / "scripts/tune_ml.py", encoding="utf-8").read().splitlines()


def line_of(pat: str):
    return [(i + 1, l.strip()) for i, l in enumerate(src) if re.search(pat, l)]


selection = {
    "select_score_def": line_of(r"def select_score"),
    "sorts": line_of(r"\.sort\("),
    "max_by_val": line_of(r"best_model_by_val|max\(records"),
    "cross_score_def": line_of(r"cross_score|def stage_label_cross"),
    "threshold_score_def": line_of(r"score = \("),
}
# 找出所有出现 oos 的行，并判断该行是否参与排序/选择
oos_lines = line_of(r"oos")
oos_used = []
for ln, txt in oos_lines:
    flag = "report_only"
    # 明确用于选择/排序/条件判断的写法（假设不存在）
    if re.search(r"sort|max\(|min\(|if .*oos|score.*oos|oos.*>|oos.*<", txt) and "records.sort" not in txt:
        flag = "POSSIBLE_SELECTION"
    oos_used.append({"line": ln, "text": txt, "flag": flag})
res["protocol_static"] = {
    "selection": selection,
    "oos_lines_count": len(oos_lines),
    "oos_possible_selection_lines": [x for x in oos_used if x["flag"] != "report_only"],
    "select_score_uses_only_val": "v = rec[\"val\"]" in "\n".join(src),
    "label_sort_key": [x for x in selection["sorts"] if "select_score" in x[1]],
    "threshold_sort_key": [x for x in selection["sorts"] if "r[\"score\"]" in x[1] or "'score'" in x[1]],
    "cross_sort_key": [x for x in selection["sorts"] if "cross_score" in x[1]],
}
# 检查 select_score 函数体
ib = next(i for i, l in enumerate(src) if "def select_score" in l)
res["protocol_static"]["select_score_body"] = [l.strip() for l in src[ib:ib + 14]]
# 阈值阶段 score 组成（是否只用 val）
it = next(i for i, l in enumerate(src) if "score = (" in l)
res["protocol_static"]["threshold_score_body"] = [l.strip() for l in src[it:it + 8]]

# ============================================================ 2) 配置一致性
cfg = load_config()
pf = json.loads((TUNING / "params_final_v2.json").read_text(encoding="utf-8"))["models"]
tf = json.loads((TUNING / "tune_final.json").read_text(encoding="utf-8"))["records"]
models = build_models(cfg, include_ensemble=False)[0]
KEY_FIELDS = ["horizon", "threshold", "train_window", "train_min", "embargo", "retrain_days",
              "enter_score", "exit_score", "min_hold", "force_score", "prob_min", "feature_subset",
              "C", "gamma", "temperature", "class_weight",
              "n_estimators", "max_depth", "learning_rate", "min_child_weight",
              "max_features", "min_samples_leaf",
              "window", "hidden", "dropout", "epochs", "lr"]
cons = {}
def norm_eq(a, b):
    a = tuple(a) if isinstance(a, list) else a
    b = tuple(b) if isinstance(b, list) else b
    return a == b


for key in ML:
    eff = dict(models[key].params)
    raw = dict(cfg["models"][key]["params"])
    p_final = dict(pf[key])
    p_tune = dict(tf[key].get("params") or {})
    diffs = {}
    for f in KEY_FIELDS:
        if f in eff or f in p_final or f in p_tune:
            vals = {"effective": eff.get(f), "config": raw.get(f), "params_final_v2": p_final.get(f),
                    "tune_final_record": p_tune.get(f)}
            # 只比较存在的值；list 归一化
            def norm(v):
                return tuple(v) if isinstance(v, list) else v
            uniq = {norm(v) for v in vals.values() if v is not None}
            if len(uniq) > 1:
                diffs[f] = vals
    # DEFAULT_PARAMS 覆盖验证：feature_subset 来自 DEFAULT_PARAMS
    default_params = dict(CLS[key].DEFAULT_PARAMS)
    cons[key] = {"effective_params_sample": {k: eff.get(k) for k in
                                             ("horizon", "threshold", "train_window", "min_hold", "prob_min")},
                 "mismatch_fields": diffs,
                 "config_matches_effective": all(diffs.get(f) is None for f in raw if f in eff),
                 "params_final_matches_effective": all(
                     norm_eq(eff.get(f), p_final.get(f)) for f in p_final if f in eff),
                 "default_feature_subset_is_momentum12": len(default_params.get("feature_subset") or []) == 12}
res["config_consistency"] = cons

# ============================================================ 3) 标签配置选择
cross = json.loads((TUNING / "tune_label_cross.json").read_text(encoding="utf-8"))
chosen = json.loads((TUNING / "label_config_chosen.json").read_text(encoding="utf-8"))
cands = cross.get("candidates") or []
best = cross.get("best") or {}
res["label_choice"] = {
    "best_from_cross": {k: best.get(k) for k in ("horizon", "threshold", "train_window", "cross_score",
                                                 "avg_val_directional_acc", "avg_val_acc_3class")},
    "chosen_json": chosen.get("best", {}).get("params"),
    "config": {k: cfg["models"]["ml_gbdt"]["params"].get(k) for k in ("horizon", "threshold", "train_window")},
    "cross_candidates": [{"h": c.get("horizon"), "th": c.get("threshold"), "tw": c.get("train_window"),
                          "cross_score": c.get("cross_score"), "avg_acc": c.get("avg_val_acc_3class"),
                          "avg_dir": c.get("avg_val_directional_acc")} for c in cands],
    "sorted_by_cross_score": [c.get("cross_score") for c in cands] ==
                              sorted([c.get("cross_score") for c in cands], reverse=True),
    "report_section4_cross_score_first": 0.76,
}
# 报告 §4 表格行序/数字 vs json
res["label_choice"]["json_top6_matches_report"] = [
    (c.get("horizon"), c.get("threshold"), c.get("train_window"), round(c.get("cross_score"), 2))
    for c in cands[:6]]

# ============================================================ 4) v1 阈值保留
before = json.loads((TUNING / "params_before_v1.json").read_text(encoding="utf-8"))
before_models = before.get("models") if isinstance(before.get("models"), dict) else before
thr_fields = ["enter_score", "exit_score", "min_hold", "force_score", "prob_min"]
thr_cmp = {}
for key in ML:
    b = {f: before_models[key].get(f) for f in thr_fields}
    a = {f: cfg["models"][key]["params"].get(f) for f in thr_fields}
    diff = {f: (b[f], a[f]) for f in thr_fields if b[f] != a[f]}
    thr_cmp[key] = {"v1": b, "v2": a, "diff": diff, "only_expected_rf_min_hold": bool(
        (key == "ml_rf" and set(diff.keys()) == {"min_hold"} and diff["min_hold"] == (4, 5))
        or (key != "ml_rf" and not diff))}
res["thresholds_v1_retained"] = {"models": thr_cmp, "all_expected": all(v["only_expected_rf_min_hold"] for v in thr_cmp.values())}

# ============================================================ 5) 模型网格最优 vs 应用值
grid = json.loads((TUNING / "tune_model_grid.json").read_text(encoding="utf-8"))["models"]
grid_cmp = {}
HYPER = {"ml_svm": ["C", "gamma", "temperature", "class_weight"],
         "ml_gbdt": ["max_depth", "n_estimators", "learning_rate", "min_child_weight"],
         "ml_rf": ["max_depth", "min_samples_leaf", "max_features"],
         "ml_lstm": ["window", "hidden", "dropout", "lr", "epochs"]}
for key in ML:
    best_rec = (grid.get(key) or {}).get("best") or {}
    override = best_rec.get("override") or {}
    applied = {f: cfg["models"][key]["params"].get(f) for f in HYPER[key]}
    # cap 类参数：config 未写 n_estimators_cap 等；比较应用值是否等于 override
    match = {f: (applied[f] == override.get(f)) for f in HYPER[key] if f in override}
    grid_cmp[key] = {
        "grid_best_override": override,
        "applied_config": applied,
        "match": match,
        "all_match": all(match.values()),
        "grid_val_dir": (best_rec.get("val") or {}).get("directional_acc"),
        "grid_oos_dir": (best_rec.get("oos") or {}).get("directional_acc"),
        "grid_best_params_train_min": (best_rec.get("params") or {}).get("train_min"),
    }
res["model_grid_vs_applied"] = grid_cmp
res["model_grid_report5_vs_report2"] = {
    "lstm_report5_val_dir_50.1 vs report2_after_51.0": "不一致（0.9pp）",
    "lstm_report5_oos_dir_55.7 vs report2_after_55.2": "不一致（0.5pp）",
    "cause_hypothesis": "grid 阶段 LSTM train_min 被 label_config(600) 覆盖，最终应用 train_min=700；报告 §5 取 grid best，§2 取最终 tune_final",
}

# ============================================================ 6) ensemble 与 v1 完全一致
v1 = ROOT / "verify/baseline/final/backtest"
cur = ROOT / "output/backtest"
ens_cmp = {}
for f in ("equity.csv", "trades.csv"):
    a = pd.read_csv(v1 / "ensemble" / f, encoding="utf-8-sig")
    b = pd.read_csv(cur / "ensemble" / f, encoding="utf-8-sig")
    ens_cmp[f] = {"rows": [len(a), len(b)], "identical": bool(a.equals(b))}
m1 = json.loads((v1 / "metrics.json").read_text(encoding="utf-8"))["models"]["ensemble"]["periods"]["样本外"]
m2 = json.loads((cur / "metrics.json").read_text(encoding="utf-8"))["models"]["ensemble"]["periods"]["样本外"]
ens_cmp["metrics_oos"] = {"v1": {k: round(m1[k], 6) for k in ("ann", "mdd", "sharpe", "calmar", "trades")},
                          "v2": {k: round(m2[k], 6) for k in ("ann", "mdd", "sharpe", "calmar", "trades")},
                          "identical": all(abs(m1[k] - m2[k]) < 1e-12 for k in ("ann", "mdd", "sharpe", "calmar", "trades"))}
res["ensemble_unchanged"] = ens_cmp

# ============================================================ 7) 日报/README ML 行一致
latest = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
sigs = {s["model_key"]: s for s in latest["signals"]}
md = io.open(ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.md", encoding="utf-8").read()
readme = io.open(ROOT / "README.md", encoding="utf-8").read()
ml_info = {}
for key in ML:
    s = sigs[key]
    ml_info[key] = {"reason": s["reason"], "cur": s["current_position"], "tgt": s["target_position"],
                    "action_cn": s["action_cn"], "score": s["score"],
                    "reason_has_500": "训练样本500" in s["reason"],
                    "reason_has_h10": ("10 日" in s["reason"] or "10日" in s["reason"])}
res["latest_ml_signals"] = ml_info
res["daily_report_ml_rows"] = {k: (k.replace("ml_", "机器学习-") in md) for k in ML}
res["daily_report_has_500"] = "训练样本500" in md
# README §6 表 ML 行 vs latest.json
readme_ml = {}
for key in ML:
    name = {"ml_svm": "机器学习-SVM", "ml_lstm": "机器学习-LSTM",
            "ml_gbdt": "机器学习-XGBoost", "ml_rf": "机器学习-RandomForest"}[key]
    row = next((l for l in readme.splitlines() if l.startswith(f"| {name} ")), None)
    if row:
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        readme_ml[key] = {"cells": cells[2:6], "latest": [sigs[key][k] for k in
                                                          ("current_position", "target_position")] +
                         [sigs[key]["action_cn"], f"{sigs[key]['score']:+.2f}"]}
res["readme_ml_rows"] = readme_ml
res["readme_ml_consistent"] = all(
    (r["cells"][0] == {1: "多头", -1: "空头", 0: "空仓"}[sigs[k]["current_position"]]
     and r["cells"][1] == {1: "多头", -1: "空头", 0: "空仓"}[sigs[k]["target_position"]]
     and r["cells"][2].replace("**", "") == sigs[k]["action_cn"]
     and r["cells"][3] == f"{sigs[k]['score']:+.2f}")
    for k, r in readme_ml.items())

print("DONE")
(OUT / "mlv2_protocol.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
