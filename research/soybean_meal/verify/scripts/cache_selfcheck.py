# -*- coding: utf-8 -*-
"""验证 ML 缓存与「最后一次运行实际使用的 df」自洽（intraday 2057 行），并复验指纹敏感性。"""
import json
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
import sm.ml_features as MF  # noqa: E402
from sm.config import load_config  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
from sm.daily import load_market_data, prepare_market_data  # noqa: E402

cfg = load_config()
data = load_market_data(cfg, refresh=False, refresh_intraday=False)
prepared = prepare_market_data(data, cfg, session_date="2026-11-06", at="14:45", use_intraday=None)
df = prepared.df
cross = MF.load_cross()
models, _ = build_models(cfg, include_ensemble=False)
out = {"prepared_rows": len(df), "prepared_range": [str(df["date"].iloc[0]), str(df["date"].iloc[-1])],
       "provisional": prepared.provisional, "data_cutoff": prepared.data_cutoff}
matches = {}
for k in ["ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]:
    fp = MF.data_fingerprint(df, models[k].params, cross)
    stored = sorted(set(pd.read_parquet(ROOT / "data/cache" / f"preds_{k}.parquet")["fingerprint"].astype(str)))
    matches[k] = {"expected_for_last_run_df": fp, "stored": stored, "match": stored == [fp]}
out["cache_matches_last_run_df"] = matches
out["all_match"] = all(v["match"] for v in matches.values())

# 敏感性：在该 df 上改 1 个 close → 指纹必须变
base = MF.data_fingerprint(df, models["ml_svm"].params, cross)
d = df.copy()
d.loc[len(d) // 2, "close"] = float(d.loc[len(d) // 2, "close"]) + 0.01
out["one_close_change_changes_fp"] = MF.data_fingerprint(d, models["ml_svm"].params, cross) != base
print(json.dumps(out, ensure_ascii=False, indent=2))
(ROOT / "verify/output/cache_selfcheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
