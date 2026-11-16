# -*- coding: utf-8 -*-
"""复现日报性能表的收益列格式化，定位 10.1% vs 10.0%。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sm.report import _performance_rows, fmt_pct  # noqa: E402

j = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
print("fmt_pct(0.1005) =", fmt_pct(0.1005, 1))
print("fmt_pct(0.100491764) =", fmt_pct(0.100491764, 1))
print("f-string 0.1005*100:", f"{0.1005 * 100:.1f}")
payload = {"signals": j["signals"], "charts": {}}
for row in _performance_rows(payload):
    print(row[0], "|", row[2], "|", row[3], "|", row[4])
# 用 charts.equity 回退时的情况
payload2 = {"signals": [{**s, "metrics": {}} for s in j["signals"]],
            "charts": {"equity": [{"model_key": "ensemble", "total_return": 0.10049176417101191,
                                   "ann": 0.0263, "mdd": -0.085, "sharpe": 0.51,
                                   "calmar": 0.31, "trades": 23}]}}
print("fallback row:", _performance_rows(payload2)[-1])
