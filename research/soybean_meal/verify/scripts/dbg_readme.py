# -*- coding: utf-8 -*-
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]


def parse_md_tables(text):
    tables, cur = [], []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
                continue
            cur.append(cells)
        else:
            if len(cur) >= 2:
                tables.append(cur)
            cur = []
    if len(cur) >= 2:
        tables.append(cur)
    return tables


readme = (ROOT / "README.md").read_text(encoding="utf-8")
latest = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
by_name = {s["display_name"]: s for s in latest["signals"]}
for tb in parse_md_tables(readme):
    if tb[0][:3] == ["模型", "类型", "上期持仓"]:
        for row in tb[1:]:
            name = row[0].replace("**", "").strip()
            s = by_name.get(name)
            print(name, "| cell:", repr(row[6]), "| prefix:", repr(row[6][:12]),
                  "| reason:", repr((s or {}).get("reason")), "| startswith:", str((s or {}).get("reason", "")).startswith(row[6][:12]))
        break
md = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
print("warning duplicates:", md.count("盘中成交量为估算值"))
