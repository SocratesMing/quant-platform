# -*- coding: utf-8 -*-
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
j = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
for s in j["signals"]:
    m = s.get("metrics") or {}
    print(s["model_key"], "oos_ret", m.get("oos_ret"), "oos_ann", m.get("oos_ann"),
          "oos_trades", m.get("oos_trades"), "keys", len(m))
print("--- charts equity")
for e in (j.get("charts") or {}).get("equity", []):
    print(e["model_key"], "total_return", e.get("total_return"), "ann", e.get("ann"), "mdd", e.get("mdd"), "trades", e.get("trades"))
