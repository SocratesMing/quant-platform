# -*- coding: utf-8 -*-
"""独立数据审计：主连连续性 / 换月自洽 / 日期覆盖 / 5m 合成 bar 与日线收盘差异。

只读 data/，输出 JSON 摘要到 verify/output/data_audit.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from sm.continuous import load_continuous  # noqa: E402
from sm.data import load_5m_cache, assign_session_date, intraday_bar  # noqa: E402

RAW = ROOT / "data" / "raw"
OUT = ROOT / "verify" / "output"
OUT.mkdir(parents=True, exist_ok=True)

res: dict = {}


def rec(key, val):
    res[key] = val
    print(f"[{key}] {json.dumps(val, ensure_ascii=False, default=str)[:1200]}")


# ---------------------------------------------------------------- 1) 主连
cont = load_continuous(RAW / "M_continuous.csv")
rec("continuous_rows", int(len(cont)))
rec("continuous_start", cont["date"].iloc[0])
rec("continuous_end", cont["date"].iloc[-1])
dup = cont["date"][cont["date"].duplicated()].tolist()
rec("duplicate_dates", dup)
rec("sorted_ascending", bool(cont["date"].is_monotonic_increasing))

c = pd.to_numeric(cont["close"], errors="coerce").to_numpy(float)
o = pd.to_numeric(cont["open"], errors="coerce").to_numpy(float)
h = pd.to_numeric(cont["high"], errors="coerce").to_numpy(float)
l = pd.to_numeric(cont["low"], errors="coerce").to_numpy(float)
ret = np.full(len(c), np.nan)
ret[1:] = c[1:] / c[:-1] - 1.0
bad9 = np.where(np.abs(ret) > 0.09)[0]
bad8 = np.where(np.abs(ret) > 0.08)[0]
rec("ret_gt_9pct_count", int(len(bad9)))
rec("ret_gt_9pct", [
    {"date": cont["date"].iloc[i], "ret": round(float(ret[i]), 6),
     "close": round(float(c[i]), 2), "prev_close": round(float(c[i - 1]), 2)}
    for i in bad9
])
rec("ret_gt_8pct_count", int(len(bad8)))
rec("ret_gt_8pct", [
    {"date": cont["date"].iloc[i], "ret": round(float(ret[i]), 6)} for i in bad8
])
rec("max_abs_ret", {"date": cont["date"].iloc[int(np.nanargmax(np.abs(ret)))],
                    "ret": round(float(np.nanmax(np.abs(ret))), 6)})
# OHLC 合法性
illegal = int(((h < np.maximum(o, c) - 1e-9) | (l > np.minimum(o, c) + 1e-9) | (l > h + 1e-9)).sum())
rec("ohlc_illegal_rows", illegal)
rec("nonpositive_prices", int(((c <= 0) | (o <= 0)).sum()))

# 日期缺口 / 覆盖
dates = pd.to_datetime(cont["date"])
gap = dates.diff().dt.days
rec("max_calendar_gap_days", int(gap.max()))
rec("gap_gt_10_days", [{"date": cont["date"].iloc[i], "gap_days": int(gap.iloc[i])} for i in np.where(gap > 10)[0]])
# 相对交易日历的缺失（用合约缓存中出现过的日期并集做参照）
cdn = sorted(p.name for p in (RAW / "contracts").glob("M*.csv"))
union_dates = set()
for name in cdn:
    try:
        d = pd.read_csv(RAW / "contracts" / name, usecols=["date"])
        union_dates |= set(pd.to_datetime(d["date"], errors="coerce").dropna().dt.strftime("%Y-%m-%d"))
    except Exception:
        pass
cont_dates = set(cont["date"])
union_from_2018 = {d for d in union_dates if d >= "2018-05-16"}
missing = sorted(union_from_2018 - cont_dates)
rec("contracts_cache_files", len(cdn))
rec("trade_dates_in_contracts_since_start", len(union_from_2018))
rec("dates_in_contracts_missing_from_continuous", len(missing))
rec("missing_sample", missing[:30])

# 主力合约序列
mc = cont["main_contract"].astype(str)
rec("roll_markers_in_continuous", int(cont["roll"].sum()))
changes = [{"date": cont["date"].iloc[i], "from": mc.iloc[i - 1], "to": mc.iloc[i],
            "roll_flag": int(cont["roll"].iloc[i])}
           for i in range(1, len(mc)) if mc.iloc[i] != mc.iloc[i - 1]]
rec("main_contract_changes", len(changes))
rec("main_contract_changes_detail", changes)
flags = cont[cont["roll"] == 1][["date", "main_contract"]].copy()
flags["prev_main"] = flags["date"].map(
    dict(zip(cont["date"].iloc[1:], mc.iloc[:-1])))
rec("roll_flag_dates", flags.to_dict("records"))
rec("last_main_contract", str(mc.iloc[-1]))

# ---------------------------------------------------------------- 2) 换月记录
rolls = pd.read_csv(RAW / "M_rolls.csv")
rec("rolls_rows", int(len(rolls)))
rec("rolls_columns", list(rolls.columns))
checks = []
for row in rolls.to_dict("records"):
    rd = str(row["date"])
    cd = str(row.get("common_date", ""))
    entry = {
        "date": rd, "from": row["from"], "to": row["to"],
        "ratio": float(row["ratio"]), "gap": float(row["gap"]), "common_date": cd,
        "common_date_le_roll": bool(cd <= rd) if cd and cd != "nan" else None,
        "continuous_has_roll_flag": bool(rd in set(cont.loc[cont["roll"] == 1, "date"])),
    }
    # 用合约缓存复算 ratio / gap
    try:
        od = pd.read_csv(RAW / "contracts" / f"{row['from']}.csv")
        nd = pd.read_csv(RAW / "contracts" / f"{row['to']}.csv")
        m = od[["date", "close"]].merge(nd[["date", "close"]], on="date", suffixes=("_old", "_new"))
        mrow = m[m["date"] == cd]
        if len(mrow):
            old_px = float(mrow["close_old"].iloc[0])
            new_px = float(mrow["close_new"].iloc[0])
            entry["recalc_ratio"] = round(new_px / old_px, 6)
            entry["recalc_gap"] = round(new_px - old_px, 2)
            entry["ratio_match"] = abs(entry["recalc_ratio"] - entry["ratio"]) < 1e-5
            entry["gap_match"] = abs(entry["recalc_gap"] - entry["gap"]) < 0.05
    except Exception as exc:  # noqa: BLE001
        entry["recalc_error"] = str(exc)
    # 换月日收益（后复权后应连续，不应出现换月跳空）
    i = int(np.searchsorted(cont["date"].to_numpy(), rd))
    if 0 < i < len(cont):
        entry["roll_date_ret"] = round(float(c[i] / c[i - 1] - 1.0), 6)
    checks.append(entry)
rec("roll_consistency", checks)
rec("roll_chain_ok", all(
    checks[i]["to"] == checks[i + 1]["from"] for i in range(len(checks) - 1)
) if len(checks) > 1 else None)
rec("all_common_dates_before_roll", all(x.get("common_date_le_roll") for x in checks if x.get("common_date_le_roll") is not None))

# 换月日收益 vs 新旧合约真实收益（比率复权理论上换月日收益 = 新合约真实收益）
# 简单检查换月日连续收益绝对值
rec("roll_date_abs_ret_max", round(max(abs(x.get("roll_date_ret", 0.0)) for x in checks), 6))

# ---------------------------------------------------------------- 3) 5m 数据
m5 = load_5m_cache(RAW / "M0_5m_cache.csv")
rec("m5_rows", int(len(m5)))
if len(m5):
    rec("m5_range", [str(m5["datetime"].iloc[0]), str(m5["datetime"].iloc[-1])])
    sessions = assign_session_date(m5, cont)["session_date"].astype(str)
    sess_counts = sessions.value_counts().sort_index()
    rec("m5_sessions", {str(k): int(v) for k, v in sess_counts.items()})
    # 对已有日线收盘的交易日，比较 14:45/15:00 合成 bar 的 close 与日线 close
    daily_idx = dict(zip(cont["date"].astype(str), c))
    cmp_rows = []
    for s in sorted(set(sessions)):
        if s not in daily_idx:
            continue
        for cutoff in ("14:45", "15:00"):
            bar = intraday_bar(m5, s, cutoff, cont)
            if bar is None:
                continue
            cmp_rows.append({
                "session": s, "cutoff": cutoff,
                "intraday_close": round(bar["close"], 2),
                "daily_close": round(float(daily_idx[s]), 2),
                "diff": round(bar["close"] - float(daily_idx[s]), 2),
                "diff_pct": round(bar["close"] / float(daily_idx[s]) - 1.0, 6),
                "bars": bar["_bars"],
                "last_bar": bar["_last_bar"],
                "volume_raw": bar["_volume_raw"],
                "volume_est": bar["volume"],
            })
    rec("intraday_vs_daily", cmp_rows)

# ---------------------------------------------------------------- 4) 跨品种覆盖 & 异常
for code in ("A0", "Y0", "B0"):
    p = RAW / f"{code}_daily.csv"
    if p.exists():
        d = pd.read_csv(p)
        dd = pd.to_datetime(d["date"], errors="coerce")
        cc = pd.to_numeric(d["close"], errors="coerce")
        r = cc.pct_change()
        rec(f"cross_{code}", {
            "rows": int(len(d)), "start": str(dd.min().date()), "end": str(dd.max().date()),
            "dup_dates": int(dd.duplicated().sum()),
            "ret_gt_8pct": int((r.abs() > 0.08).sum()),
            "ret_gt_8pct_dates": [str(dd.iloc[i].date()) for i in np.where((r.abs() > 0.08).to_numpy())[0]],
        })

# ---------------------------------------------------------------- 5) 与 README / SPEC 声明对比
rec("readme_claims", {
    "start_claim": "2018-05-16",
    "no_abs_ret_gt_8pct_claim": True,
    "actual_ret_gt_8pct_count": int(len(bad8)),
    "actual_start": cont["date"].iloc[0],
    "actual_rows_claim_2056plus": int(len(cont)),
})

(OUT / "data_audit.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(f"\nwritten: {OUT / 'data_audit.json'}")
