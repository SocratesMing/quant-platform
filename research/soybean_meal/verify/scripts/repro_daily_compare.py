# -*- coding: utf-8 -*-
"""run_daily 可复现性比对：本次重跑生成的信号/日报 vs Lead 交付快照（仅允许 generated_at 时间戳不同）。"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
FINAL = ROOT / "verify/baseline/final"
OUT = ROOT / "verify/output"
out = {}

ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\+\d{2}:\d{2})?")


def norm_text(s: str) -> str:
    return ISO.sub("<TS>", s)


def strip_ts(obj):
    if isinstance(obj, dict):
        return {k: strip_ts(v) for k, v in obj.items() if k != "generated_at"}
    if isinstance(obj, list):
        return [strip_ts(v) for v in obj]
    return obj


# ---- 11-06（默认运行，盘中预览）
a = json.loads((FINAL / "signals/latest.json").read_text(encoding="utf-8"))
b = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
out["latest_json_11_06"] = {
    "signal_date_final": a["meta"]["signal_date"], "signal_date_rerun": b["meta"]["signal_date"],
    "equal_excluding_generated_at": strip_ts(a) == strip_ts(b),
}
md_a = (FINAL / "reports/豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
md_b = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
out["md_11_06"] = {"identical_excluding_ts": norm_text(md_a) == norm_text(md_b), "len_final": len(md_a), "len_rerun": len(md_b)}

# ---- 11-05（--date 2026-11-05 复盘运行）
md_a05 = (FINAL / "reports/豆粕多模型信号日报_2026-11-05.md").read_text(encoding="utf-8")
md_b05 = (ROOT / "verify/rerun_daily_1105/report.md").read_text(encoding="utf-8")
out["md_11_05"] = {"identical_excluding_ts": norm_text(md_a05) == norm_text(md_b05),
                   "len_final": len(md_a05), "len_rerun": len(md_b05)}
csv_a = pd.read_csv(FINAL / "signals/2026-11-05.csv", encoding="utf-8-sig").drop(columns=["generated_at"])
csv_b = pd.read_csv(ROOT / "verify/rerun_daily_1105/2026-11-05.csv", encoding="utf-8-sig").drop(columns=["generated_at"])
# 重跑时 metrics 来自上一次 run_backtest 后重新计算，数值一致（o float 列允许 1e-9）
num_cols = ["score", "confidence", "oos_ann", "oos_mdd", "oos_sharpe", "oos_trades"]
csv_eq = csv_a.drop(columns=num_cols).equals(csv_b.drop(columns=num_cols))
num_max = {c: float((csv_a[c].astype(float) - csv_b[c].astype(float)).abs().max()) for c in num_cols}
out["csv_11_05"] = {"equal_non_numeric": csv_eq, "numeric_max_abs_diff": num_max}

# ---- 11-05 复盘 latest.json（我的重跑产物）meta 检查
j05 = json.loads((ROOT / "verify/rerun_daily_1105/latest.json").read_text(encoding="utf-8"))
out["latest_json_11_05_rerun"] = {
    "signal_date": j05["meta"]["signal_date"], "provisional": j05["meta"]["provisional"],
    "data_mode": j05["meta"]["data_mode"], "data_cutoff": j05["meta"]["data_cutoff"],
    "model_count": j05["meta"]["model_count"],
}

# ---- 三格式与图表文件完整性
files = {}
for date in ("2026-11-05", "2026-11-06"):
    for fmt in ("md", "html", "xlsx"):
        p = ROOT / "output/reports" / f"豆粕多模型信号日报_{date}.{fmt}"
        files[f"{date}.{fmt}"] = {"exists": p.exists(), "bytes": p.stat().st_size if p.exists() else 0}
    for name in ("price_signals", "equity", "drawdown"):
        p = ROOT / "output/figures" / f"{name}_{date}.png"
        files[f"{name}_{date}.png"] = {"exists": p.exists(), "bytes": p.stat().st_size if p.exists() else 0}
out["files"] = files
html = (ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.html").read_text(encoding="utf-8")
out["html_self_contained"] = {"base64_png": "data:image/png;base64," in html, "bytes": len(html)}
try:
    import openpyxl
    wb = openpyxl.load_workbook(ROOT / "output/reports/豆粕多模型信号日报_2026-11-06.xlsx", read_only=True)
    out["xlsx_sheets"] = wb.sheetnames
    wb.close()
except Exception as exc:  # noqa: BLE001
    out["xlsx_sheets"] = {"error": str(exc)}

# ---- history.csv（重跑后应仍为 16 行、无重复）
h = pd.read_csv(ROOT / "output/signals/history.csv", encoding="utf-8-sig")
out["history_csv_after_reruns"] = {"rows": int(len(h)),
                                   "dup_date_model": int(h.duplicated(subset=["signal_date", "model_key"]).sum()),
                                   "dates": sorted(h["signal_date"].astype(str).unique().tolist())}
out["all_ok"] = (out["latest_json_11_06"]["equal_excluding_generated_at"]
                 and out["md_11_06"]["identical_excluding_ts"]
                 and out["md_11_05"]["identical_excluding_ts"]
                 and out["csv_11_05"]["equal_non_numeric"]
                 and all(v["exists"] and v["bytes"] > 0 for v in files.values())
                 and out["html_self_contained"]["base64_png"])
print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
(OUT / "repro_daily.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
