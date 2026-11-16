# -*- coding: utf-8 -*-
"""复验 Lead 对 ML 预测缓存指纹的修复（P1）：
同一行数 / 同一日期下，修改 1 个 close / open / volume / hold，或修改跨品种 1 个 close，
指纹必须改变；未修改时必须一致。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sm.config import load_config  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.ml_features import data_fingerprint, cross_fingerprint, _frame_digest  # noqa: E402
from sm.models.registry import build_models  # noqa: E402
import sm.ml_features as MF  # noqa: E402

cfg = load_config()
daily = load_continuous(ROOT / "verify/baseline/M_continuous_snapshot.csv")
models, _ = build_models(cfg, include_ensemble=False)
params = dict(models["ml_svm"].params)
cross = MF.load_cross()

i = len(daily) // 2
base = data_fingerprint(daily, params, cross)
out: dict = {"rows": len(daily), "probe_row": int(i), "date": str(daily["date"].iloc[i])}


def fp(d, c=None):
    return data_fingerprint(d, params, cross if c is None else c)


out["base"] = base
out["same_copy"] = {"fp": fp(daily.copy()), "changed": fp(daily.copy()) != base}

d = daily.copy()
d.loc[i, "close"] = float(d.loc[i, "close"]) + 0.01
out["close_plus_0.01"] = {"fp": fp(d), "changed": fp(d) != base}

d = daily.copy()
d.loc[i, "open"] = float(d.loc[i, "open"]) + 1.0
out["open_plus_1"] = {"fp": fp(d), "changed": fp(d) != base}

d = daily.copy()
d.loc[i, "volume"] = float(d.loc[i, "volume"]) + 1.0
out["volume_plus_1"] = {"fp": fp(d), "changed": fp(d) != base}

d = daily.copy()
d.loc[i, "hold"] = float(d.loc[i, "hold"]) + 1.0
out["hold_plus_1"] = {"fp": fp(d), "changed": fp(d) != base}

d = daily.copy()
d.loc[i, "high"] = float(d.loc[i, "high"]) + 1.0
out["high_plus_1"] = {"fp": fp(d), "changed": fp(d) != base}

# 历史整体缩放（模拟复权重算）：所有价格 ×1.02，行数/日期不变
d = daily.copy()
for col in ("open", "high", "low", "close"):
    d[col] = pd.to_numeric(d[col], errors="coerce") * 1.02
out["all_prices_rescaled_1.02"] = {"fp": fp(d), "changed": fp(d) != base}

# 跨品种单点修改
cross2 = {k: v.copy() for k, v in cross.items()}
k0 = "A0" if "A0" in cross2 else next(iter(cross2))
j = len(cross2[k0]) // 2
cross2[k0].loc[j, "close"] = float(cross2[k0].loc[j, "close"]) + 0.01
out["cross_close_plus_0.01"] = {
    "cross_fp_before": cross_fingerprint(cross)[k0],
    "cross_fp_after": cross_fingerprint(cross2)[k0],
    "fp_changed": fp(daily, cross2) != base,
}


# 旧的碰撞场景（改一半价格 ×1.10）现在应失效
d = daily.copy()
d.loc[len(d) // 2:, ["open", "high", "low", "close"]] = (
    d.loc[len(d) // 2:, ["open", "high", "low", "close"]].astype(float) * 1.10)
out["old_collision_scenario"] = {"fp": fp(d), "collision": fp(d) == base}

# 参数变化仍然改变指纹
out["param_changed"] = {"changed": data_fingerprint(daily, {**params, "enter_score": 0.99}, cross) != base}

# 摘要函数对单个值敏感
arr = np.arange(10, dtype=float)
df_a = pd.DataFrame({"close": arr})
df_b = df_a.copy()
df_b.loc[3, "close"] = 3.01
out["_frame_digest_sensitive"] = _frame_digest(df_a) != _frame_digest(df_b)

out["all_pass"] = (
    out["same_copy"]["changed"] is False
    and all(v["changed"] for k, v in out.items()
            if isinstance(v, dict) and "changed" in v and k != "same_copy")
    and not out["old_collision_scenario"]["collision"]
)
print(json.dumps(out, ensure_ascii=False, indent=2))
(ROOT / "verify/output/fingerprint_reverify.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
