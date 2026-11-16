# -*- coding: utf-8 -*-
"""修正 mlv2_ff_acc.json 中「复算 vs 报告§2」的字段映射（原脚本 after/before 索引错位），并补充汇总。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
p = ROOT / "verify/output/mlv2_ff_acc.json"
d = json.loads(p.read_text(encoding="utf-8"))
REPORT2 = {
    "ml_svm": {"val_dir": 59.7, "val_acc": 56.0, "val_bal": 32.1, "val_cov": 100.0,
               "oos_dir": 47.8, "oos_acc": 45.2, "oos_bal": 31.9, "oos_cov": 100.0},
    "ml_gbdt": {"val_dir": 63.4, "val_acc": 59.5, "val_bal": 39.4, "val_cov": 100.0,
                "oos_dir": 52.5, "oos_acc": 49.6, "oos_bal": 35.0, "oos_cov": 100.0},
    "ml_rf": {"val_dir": 59.2, "val_acc": 55.5, "val_bal": 32.5, "val_cov": 100.0,
              "oos_dir": 51.0, "oos_acc": 48.2, "oos_bal": 34.0, "oos_cov": 100.0},
    "ml_lstm": {"val_dir": 51.0, "val_acc": 43.2, "val_bal": 38.1, "val_cov": 86.7,
                "oos_dir": 55.2, "oos_acc": 45.9, "oos_bal": 35.8, "oos_cov": 86.7},
}
cmp = {}
for key, rep in REPORT2.items():
    full = d[f"full_{key}"]
    v, o = full["val"], full["oos"]
    got = {
        "val_dir": round(v["directional_acc"] * 100, 2),
        "val_acc": round(v["acc_3class"] * 100, 2),
        "val_bal": round(v["balanced_acc"] * 100, 2),
        "val_cov": round(v["coverage"] * 100, 2),
        "oos_dir": round(o["directional_acc"] * 100, 2),
        "oos_acc": round(o["acc_3class"] * 100, 2),
        "oos_bal": round(o["balanced_acc"] * 100, 2),
        "oos_cov": round(o["coverage"] * 100, 2),
    }
    diffs = {f: round(got[f] - rep[f], 3) for f in got}
    cmp[key] = {"got": got, "report_v2": rep, "diffs": diffs,
                "max_abs_diff": max(abs(x) for x in diffs.values()),
                "within_0.5pp": max(abs(x) for x in diffs.values()) <= 0.5}
d["accuracy_vs_report"] = cmp
d["accuracy_all_within_0.005"] = all(v["within_0.5pp"] for v in cmp.values())
# 汇总：截断一致性、隔离
d["summary"] = {
    "accuracy_all_within_0.5pp": d["accuracy_all_within_0.005"],
    "isolation_all_ok": all(d[f"full_{k}"]["isolation"]["violations"] == 0 for k in REPORT2)
                        and all(d[f"full_{k}"]["isolation"]["h+e"] == 16 for k in REPORT2),
    "target_equiv_production": all(d[f"full_{k}"]["target_mismatch_vs_production"] == 0 for k in REPORT2),
    "truncation_all_ok": all(v["target_mismatch_full"] == 0 and v["target_mismatch_last20"] == 0
                             for c in ("2022-06-30", "2024-01-31", "2026-06-30")
                             for v in d[f"trunc_{c}"].values())
                        and all(d["ensemble_trunc"][c]["target_mismatch_full"] == 0
                                and d["ensemble_trunc"][c]["target_mismatch_last20"] == 0
                                for c in ("2022-06-30", "2024-01-31", "2026-06-30")),
    "lstm_deterministic": d["lstm_determinism"]["same_targets"] and d["lstm_determinism"]["max_prob_diff"] == 0.0,
    "cache_fingerprint_ok": all(v.get("match") for v in d["preds_cache_fingerprint"].values()),
    "report3_all_match": d["report3_trading_vs_metrics"]["all_match"],
    "report1_avg_ok": d["report_section1_averages"]["match_within_0.05"],
}
print(json.dumps(d["summary"], ensure_ascii=False, indent=2))
print(json.dumps({k: {"maxdiff": v["max_abs_diff"], "ok": v["within_0.5pp"]} for k, v in cmp.items()}, ensure_ascii=False))
p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
