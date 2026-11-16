# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for name in ("豆粕多模型信号日报_2026-11-06.md", "豆粕多模型信号日报_2026-11-05.md"):
    md = (ROOT / "output/reports" / name).read_text(encoding="utf-8")
    print("=" * 30, name)
    sec = md.split("## 七、绩效明细")[-1].split("## 八")[0]
    for line in sec.splitlines():
        if line.startswith("| 综合信号") or line.startswith("| 趋势模型"):
            print(line)
    idx = md.find("10.1%")
    print("idx 10.1%:", idx, repr(md[max(0, idx - 120): idx + 40]) if idx >= 0 else None)
