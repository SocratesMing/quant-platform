# -*- coding: utf-8 -*-
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
md = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
for line in md.splitlines():
    if line.startswith("| 趋势模型") or line.startswith("| 综合信号") or line.startswith("| 机器学习-SVM"):
        print(repr(line[:160]))
m = json.loads((ROOT / "output/backtest/metrics.json").read_text(encoding="utf-8"))
for k in ["trend", "ensemble", "ml_svm"]:
    p = m["models"][k]["periods"]["样本外"]
    print(k, "ret", p["ret"], "->", f"{p['ret']*100:.1f}%")
