# -*- coding: utf-8 -*-
"""补数据审计：合约数量 / 主力覆盖 / README-SPEC 声明一致性。"""
import json
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
cont = pd.read_csv(ROOT / "data/raw/M_continuous.csv")
raw = ROOT / "data/raw/contracts"
files = sorted(p.stem for p in raw.glob("M*.csv") if p.stem.startswith("M") and p.stem[1:].isdigit())
sizes = {f: len(pd.read_csv(raw / f"{f}.csv")) for f in files}
used = sorted(set(cont["main_contract"].astype(str)))
readme = (ROOT / "README.md").read_text(encoding="utf-8")

out = {
    "contract_cache_files": len(files),
    "contract_files_with_ge30_rows": sum(1 for v in sizes.values() if v >= 30),
    "contract_files_empty_or_short": {k: v for k, v in sizes.items() if v < 30},
    "distinct_main_contracts_used": len(used),
    "used_contracts": used,
    "first_used": used[0] if used else None,
    "last_used": used[-1] if used else None,
    "continuous_rows": len(cont),
    "continuous_start": cont["date"].iloc[0],
    "continuous_end": cont["date"].iloc[-1],
    "raw_M0_daily_exists": (ROOT / "data/raw/M0_daily.csv").exists(),
    "raw_M0_daily_rows": len(pd.read_csv(ROOT / "data/raw/M0_daily.csv")) if (ROOT / "data/raw/M0_daily.csv").exists() else 0,
    "rolls_rows": len(pd.read_csv(ROOT / "data/raw/M_rolls.csv")),
    "readme_claims": {
        "26_contracts": "26 个真实合约" in readme,
        "26_contracts_actual_files": len(files),
        "2056plus_rows": "2056+ 根日线" in readme,
        "75_tests": "**75 项**测试通过" in readme,
        "80plus_tests_dir": "80+ 项测试" in readme,
        "m1905_m2709": "M1905 ~ M2709" in readme,
        "no_ret_gt8": "无 |日收益|>8%" in readme,
    },
}
print(json.dumps(out, ensure_ascii=False, indent=2))
(ROOT / "verify/output/data_audit_extra.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
