# -*- coding: utf-8 -*-
import json
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
old = json.loads((ROOT / "verify/baseline/metrics_before.json").read_text(encoding="utf-8"))
new = json.loads((ROOT / "output/backtest/metrics.json").read_text(encoding="utf-8"))
ba = json.loads((ROOT / "verify/output/backtest_audit.json").read_text(encoding="utf-8"))
print("pre-fix vs post-fix end_equity (全样本):")
for k in old["models"]:
    o = old["models"][k]["periods"]["全样本"]["end_equity"]
    n = new["models"][k]["periods"]["全样本"]["end_equity"]
    print(k, "old", o, "new", n, "delta", round(n - o, 4))
print()
print("identity:", json.dumps(ba["accounting_identity"], ensure_ascii=False))
print("trades:", {k: ba["models"][k]["trade_rows"] for k in ba["models"]})
print("last row position:", {k: ba["models"][k]["last_row_position_col"] for k in ba["models"]})
print("manual trades:", len(ba["manual_trades"]), "all ok:", ba["manual_trades_all_ok"])
print("metric mismatches:", len(ba["metric_mismatches"]), "readme_all_ok:", ba["readme_all_ok"])
print("mtm:", {k: ba["models"][k]["mtm_resid_max"] for k in ba["models"]})
