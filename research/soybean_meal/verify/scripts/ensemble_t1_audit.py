# -*- coding: utf-8 -*-
"""补：综合信号 ensemble 的 T+1 执行审计（position 应等于前一日 desired，末行强平除外）。"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
eq = pd.read_csv(ROOT / "output/backtest/ensemble/equity.csv")
tgt = eq["target"].to_numpy(int)      # DataFrame 中的 target 已是「T-1 信号，T 执行」的 desired
pos = eq["position"].to_numpy(int)
changes = 0
same_day = 0
other = []
for i in range(1, len(eq)):
    if pos[i] != pos[i - 1]:
        changes += 1
        if pos[i] != tgt[i]:
            if pos[i] == 0 and i == len(eq) - 1:
                other.append({"date": eq["date"].iloc[i], "kind": "eod_forced_close"})
            else:
                other.append({"date": eq["date"].iloc[i], "pos": int(pos[i]), "desired": int(tgt[i])})
        # 是否偷价：当日执行了当日信号（用 tgt[i] 与原始信号无法直接区分，但 target 列已延迟，故只需检查 pos==target）
out = {"rows": len(eq), "position_changes": changes, "pos_ne_target": int((pos != tgt).sum()),
       "pos_ne_target_rows": [{"date": eq["date"].iloc[i], "pos": int(pos[i]), "target": int(tgt[i])}
                              for i in np.where(pos != tgt)[0]][:5],
       "other_issues": other}
print(json.dumps(out, ensure_ascii=False, indent=2))
(ROOT / "verify/output/ensemble_t1.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
