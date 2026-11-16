# -*- coding: utf-8 -*-
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
m = json.loads((ROOT / "output/backtest/metrics.json").read_text(encoding="utf-8"))
print("generated_at", m["generated_at"])
for p in ["样本内", "样本外", "全样本"]:
    print("---", p)
    for k, v in m["models"].items():
        x = v["periods"][p]
        print(f"{k:12s} ann={x['ann']*100:6.2f}% mdd={x['mdd']*100:6.2f}% sharpe={x['sharpe']:6.2f} "
              f"calmar={x['calmar']:5.2f} trades={x['trades']:3d} win={x['win_rate']*100:5.1f}% pf={x['profit_factor']:5.2f}")
bh = json.loads((ROOT / "output/backtest/buy_and_hold.json").read_text(encoding="utf-8"))
print("bh IS", {k: round(bh["periods"]["样本内"][k], 4) for k in ("ann", "mdd", "sharpe", "calmar", "trades")})
print("bh OOS", {k: round(bh["periods"]["样本外"][k], 4) for k in ("ann", "mdd", "sharpe", "calmar", "trades")})
