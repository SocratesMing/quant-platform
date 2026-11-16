# -*- coding: utf-8 -*-
"""可复现性比对：重跑 run_backtest --no-refresh 后的 output/backtest 与 Lead 交付快照比对。"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "verify/baseline/final/backtest"
NEW = ROOT / "output/backtest"
OUT = ROOT / "verify/output"
out = {}

old_m = json.loads((OLD / "metrics.json").read_text(encoding="utf-8"))
new_m = json.loads((NEW / "metrics.json").read_text(encoding="utf-8"))
out["generated_at_old"] = old_m["generated_at"]
out["generated_at_new"] = new_m["generated_at"]
out["spec_identical"] = old_m["spec"] == new_m["spec"]
out["periods_identical"] = old_m["periods"] == new_m["periods"]
model_cmp = {}
for k in old_m["models"]:
    c = {}
    for p in ["全样本", "样本内", "样本外"]:
        a, b = old_m["models"][k]["periods"][p], new_m["models"][k]["periods"][p]
        c[p] = {f: {"diff": abs(float(b[f]) - float(a[f])), "rel": abs(float(b[f]) - float(a[f])) / max(abs(float(a[f])), 1e-12)}
                for f in ["ret", "ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades", "end_equity", "fees"]}
    model_cmp[k] = c
out["metrics"] = model_cmp
out["metrics_all_identical"] = all(
    v["diff"] < 1e-9 for c in model_cmp.values() for p in c.values() for v in p.values()
)
# 逐模型 CSV（equity/trades）比对：重跑含 float_format %.4f，应完全一致
csv_cmp = {}
for k in old_m["models"]:
    a = pd.read_csv(OLD / k / "equity.csv", encoding="utf-8-sig")
    b = pd.read_csv(NEW / k / "equity.csv", encoding="utf-8-sig")
    same_cols = list(a.columns) == list(b.columns)
    same_rows = len(a) == len(b)
    max_eq = float(np.max(np.abs(a["equity"].to_numpy(float) - b["equity"].to_numpy(float)))) if same_rows else None
    same_pos = bool(np.array_equal(a["position"].to_numpy(int), b["position"].to_numpy(int))) if same_rows else None
    ta = pd.read_csv(OLD / k / "trades.csv", encoding="utf-8-sig")
    tb = pd.read_csv(NEW / k / "trades.csv", encoding="utf-8-sig")
    same_trades = len(ta) == len(tb) and bool(np.allclose(ta["pnl"].to_numpy(float), tb["pnl"].to_numpy(float), atol=1e-9))
    csv_cmp[k] = {"same_cols": same_cols, "same_rows": same_rows, "max_abs_equity_diff": max_eq,
                  "position_identical": same_pos, "trades_identical": same_trades,
                  "old_trades": int(len(ta)), "new_trades": int(len(tb))}
out["csv"] = csv_cmp
out["csv_all_identical"] = all(v["position_identical"] and v["trades_identical"] and v["same_cols"]
                               and (v["max_abs_equity_diff"] or 0) < 1e-9 for v in csv_cmp.values())
# summary.csv / buy_and_hold 比对
a = (OLD / "summary.csv").read_text(encoding="utf-8")
b = (NEW / "summary.csv").read_text(encoding="utf-8")
out["summary_csv_identical"] = a == b
ba = json.loads((OLD / "buy_and_hold.json").read_text(encoding="utf-8"))
bb = json.loads((NEW / "buy_and_hold.json").read_text(encoding="utf-8"))
out["buy_and_hold_identical"] = ba["periods"] == bb["periods"]

# 重跑后的 ML 缓存应已恢复为全量 2056 行且指纹匹配
cache = {}
for k in ["ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]:
    p = ROOT / "data/cache" / f"preds_{k}.parquet"
    if p.exists():
        d = pd.read_parquet(p)
        cache[k] = {"rows": int(len(d)), "range": [str(d["date"].iloc[0]), str(d["date"].iloc[-1])],
                    "fingerprint": sorted(set(d["fingerprint"].astype(str)))}
out["cache_after_rerun"] = cache
print(json.dumps(out, ensure_ascii=False, indent=2, default=str)[:5000])
(OUT / "repro_backtest.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print("\nSUMMARY")
print("metrics identical:", out["metrics_all_identical"], "| csv identical:", out["csv_all_identical"],
      "| summary identical:", out["summary_csv_identical"], "| bh identical:", out["buy_and_hold_identical"])
