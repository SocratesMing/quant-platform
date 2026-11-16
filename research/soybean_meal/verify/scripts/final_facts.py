# -*- coding: utf-8 -*-
"""收尾汇总：缓存指纹最终状态、README 声明、buy&hold、盘中标记等证据。"""
import json
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
out = {}

# 1) ML 缓存最终状态 vs 期望指纹
ff = json.loads((ROOT / "verify/output/ff_audit.json").read_text(encoding="utf-8"))
expected = ff["expected_fingerprint_full_daily"]
cache_final = {}
for k in ["ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]:
    d = pd.read_parquet(ROOT / "data/cache" / f"preds_{k}.parquet")
    stored = sorted(set(d["fingerprint"].astype(str)))
    cache_final[k] = {"rows": int(len(d)), "range": [str(d["date"].iloc[0]), str(d["date"].iloc[-1])],
                      "fingerprint": stored, "expected": expected.get(k), "match": stored == [expected.get(k)]}
out["ml_cache_final"] = cache_final
out["ml_cache_all_match"] = all(v["match"] for v in cache_final.values())

# 2) README / SPEC 声明
readme = (ROOT / "README.md").read_text(encoding="utf-8")
spec = (ROOT / "docs/SPEC.md").read_text(encoding="utf-8")
files = list((ROOT / "data/raw/contracts").glob("M*.csv"))
used = sorted(set(pd.read_csv(ROOT / "data/raw/M_continuous.csv")["main_contract"].astype(str)))
out["claims"] = {
    "readme_contract_claim_26_M1905_M2709": "26 个真实合约" in readme and "M1905 ~ M2709" in readme,
    "actual_contract_cache_files": len(files),
    "actual_contracts_used": len(used),
    "actual_last_main": used[-1],
    "readme_test_count_75": "**75 项**测试通过" in readme,
    "actual_tests": 77,
    "readme_structure_80plus": "80+ 项测试" in readme,
    "spec_says_no_lookahead_hard_constraint": "无未来函数是硬约束" in spec,
    "readme_says_no_ret_gt8": "无 |日收益|>8%" in readme,
}

# 3) buy_and_hold 与 README 基准行
bh = json.loads((ROOT / "output/backtest/buy_and_hold.json").read_text(encoding="utf-8"))
oos = bh["periods"]["样本外"]
is_ = bh["periods"]["样本内"]
out["buy_and_hold"] = {
    "IS": {"readme": {"ann": 0.075, "mdd": -0.079, "sharpe": 1.00, "calmar": 0.94},
           "metrics": {k: round(is_[k], 4) for k in ("ann", "mdd", "sharpe", "calmar", "trades")}},
    "OOS": {"readme": {"ann": 0.003, "mdd": -0.137, "sharpe": 0.08, "calmar": 0.02},
            "metrics": {k: round(oos[k], 4) for k in ("ann", "mdd", "sharpe", "calmar", "trades")}},
}

# 4) 盘中标记
md06 = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
md05 = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-05.md").read_text(encoding="utf-8")
latest = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
out["intraday_markup"] = {
    "latest_meta_provisional": latest["meta"]["provisional"],
    "latest_meta_data_mode": latest["meta"]["data_mode"],
    "latest_meta_data_cutoff": latest["meta"]["data_cutoff"],
    "md06_badge": "🟡 盘中预览" in md06,
    "md06_cutoff_line": "数据截止：2026-11-06 11:30" in md06,
    "md05_badge": "🟢 收盘信号" in md05,
    "md05_cutoff_line": "数据截止：2026-11-05 15:00" in md05,
    "md06_volume_estimate_warning": md06.count("盘中成交量为估算值"),
}

# 5) 5m 合成 bar 与日线收盘差异（引用 data_audit）
da = json.loads((ROOT / "verify/output/data_audit.json").read_text(encoding="utf-8"))
rows = da.get("intraday_vs_daily", [])
d1445 = [r for r in rows if r["cutoff"] == "14:45" and r["bars"] and r["bars"] > 60]
out["intraday_vs_close"] = {
    "sessions_full_day": len(d1445),
    "max_abs_diff_pct": max(abs(r["diff_pct"]) for r in d1445) if d1445 else None,
    "max_abs_diff_yuan": max(abs(r["diff"]) for r in d1445) if d1445 else None,
    "sample": d1445[:3],
    "partial_session_note": [r for r in rows if r["session"] == "2026-10-16"][:2],
}

# 6) 数据审计关键结论引用
out["data_audit_key"] = {
    "rows": da["continuous_rows"], "start": da["continuous_start"], "end": da["continuous_end"],
    "ret_gt_9pct": da["ret_gt_9pct_count"], "ret_gt_8pct": da["ret_gt_8pct_count"],
    "max_abs_ret": da["max_abs_ret"], "duplicates": da["duplicate_dates"],
    "rolls": da["rolls_rows"], "roll_chain_ok": da["roll_chain_ok"],
    "all_common_dates_before_roll": da["all_common_dates_before_roll"],
    "missing_dates_vs_contracts": da["dates_in_contracts_missing_from_continuous"],
}
print(json.dumps(out, ensure_ascii=False, indent=2, default=str)[:6000])
(ROOT / "verify/output/final_facts.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
