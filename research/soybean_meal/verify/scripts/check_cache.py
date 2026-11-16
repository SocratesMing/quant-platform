# -*- coding: utf-8 -*-
"""检查 ML 预测缓存指纹与当前数据/参数是否匹配（缓存有效性）。"""
from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sm.config import load_config  # noqa: E402
from sm.data import load_all  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
import sm.ml_features as MF  # noqa: E402

cfg = load_config()
data = load_all(cfg, refresh=False, intraday=False)
df = data["daily"]
print("daily", len(df), df["date"].iloc[0], df["date"].iloc[-1])
models, warns = build_models(cfg, include_ensemble=False)
print("warns", warns)
for k, m in models.items():
    if k not in ("ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"):
        continue
    p = m.params
    fp = MF.data_fingerprint(df, p, None)
    path = MF.cache_path(k)
    cached = pd.read_parquet(path)
    cfp = set(cached["fingerprint"].astype(str).unique().tolist())
    predmask = cached["score"].ne(0) | cached["target"].ne(0)
    first_pred = cached.loc[predmask, "date"].iloc[0] if predmask.any() else None
    print(k, "fp", fp, "cached", cfp, "match", cfp == {fp}, "rows", len(cached),
          "nonzero", int(predmask.sum()), "first_nonzero", first_pred,
          "targets", {int(v): int((cached["target"] == v).sum()) for v in (-1, 0, 1)})

