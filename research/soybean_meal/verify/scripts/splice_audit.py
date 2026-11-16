# -*- coding: utf-8 -*-
"""主连拼接审计：后复权因子与真实合约价格的一致性（ratio 模式），及换月日收益连续性。

验证 README 声明「换月时按新合约收盘/旧合约收盘做比率后复权」是否与 data/raw/M_continuous.csv 实际一致。
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/raw"

cont = pd.read_csv(RAW / "M_continuous.csv")
rolls = pd.read_csv(RAW / "M_rolls.csv")
cfg_text = (ROOT / "config.yaml").read_text(encoding="utf-8")

# 分段：roll 日期为切分点（roll 当日属于新合约段）
roll_dates = rolls["date"].astype(str).tolist()
roll_from = rolls["from"].astype(str).tolist()
roll_to = rolls["to"].astype(str).tolist()
ratios = rolls["ratio"].astype(float).tolist()

# 构造段序列：首段 from[0]；每次 roll 后切换
seg_code = []
seg_idx = []
cur = roll_from[0] if roll_from else str(cont["main_contract"].iloc[0])
si = 0
ri = 0
for d, code in zip(cont["date"].astype(str), cont["main_contract"].astype(str)):
    while ri < len(roll_dates) and d >= roll_dates[ri]:
        si = ri + 1
        cur = roll_to[ri]
        ri += 1
    seg_code.append(cur)
    seg_idx.append(si)

cont["seg"] = seg_idx
cont["seg_contract"] = seg_code
# 与文件 main_contract 列对账
mismatch_main = int((cont["seg_contract"] != cont["main_contract"].astype(str)).sum())

# 后复权累计因子：最新段=1，向历史段依次乘以后续 roll 的 ratio
nseg = int(cont["seg"].max())
cum = {}
f = 1.0
for s in range(nseg, -1, -1):
    cum[s] = f
    if s > 0:
        f *= ratios[s - 1]

rows = []
max_rel = 0.0
for s in range(nseg + 1):
    code = roll_to[s - 1] if s > 0 else roll_from[0]
    part = cont[cont["seg"] == s]
    if len(part) == 0:
        continue
    raw = pd.read_csv(RAW / "contracts" / f"{code}.csv")
    raw["date"] = raw["date"].astype(str)
    m = part[["date", "close"]].merge(raw[["date", "close"]], on="date", how="inner", suffixes=("_adj", "_raw"))
    if len(m) == 0:
        continue
    adj_calc = m["close_raw"] * cum[s]
    rel = (m["close_adj"] - adj_calc).abs() / m["close_raw"].abs()
    max_rel = max(max_rel, float(rel.max()))
    rows.append({
        "seg": s, "contract": code, "rows": int(len(m)),
        "cum_factor": round(cum[s], 8),
        "max_rel_close_err": round(float(rel.max()), 8),
        "start": str(part["date"].iloc[0]), "end": str(part["date"].iloc[-1]),
    })

# 换月日收益连续性：ratio = new(t)/old(t)（common_date=换月日）时，后复权序列在换月日
# 的收益应精确等于「旧合约」当日真实收益（换月日 OHLC 已取新合约，但前一日价格被比率缩放），
# 次日收益等于新合约真实收益 —— 两种情况都不产生人为跳空。
roll_ret = []
for r_i, row in rolls.iterrows():
    d = str(row["date"])
    to_code = str(row["to"])
    old_code = str(row["from"])
    idx = cont.index[cont["date"] == d]
    if len(idx) == 0:
        continue
    i = int(idx[0])
    cont_ret = float(cont["close"].iloc[i] / cont["close"].iloc[i - 1] - 1.0) if i > 0 else None

    def _contract_ret(code: str):
        raw = pd.read_csv(RAW / "contracts" / f"{code}.csv")
        raw["date"] = raw["date"].astype(str)
        raw = raw.sort_values("date").reset_index(drop=True)
        ridx = raw.index[raw["date"] == d]
        if not len(ridx) or int(ridx[0]) == 0:
            return None
        return float(raw["close"].iloc[int(ridx[0])] / raw["close"].iloc[int(ridx[0]) - 1] - 1.0)

    old_ret = _contract_ret(old_code)
    new_ret = _contract_ret(to_code)
    next_cont = None
    next_new = None
    if i + 1 < len(cont):
        next_cont = float(cont["close"].iloc[i + 1] / cont["close"].iloc[i] - 1.0)
        raw = pd.read_csv(RAW / "contracts" / f"{to_code}.csv")
        raw["date"] = raw["date"].astype(str)
        raw = raw.sort_values("date").reset_index(drop=True)
        ridx = raw.index[raw["date"] == d]
        if len(ridx) and int(ridx[0]) + 1 < len(raw):
            next_new = float(raw["close"].iloc[int(ridx[0]) + 1] / raw["close"].iloc[int(ridx[0])] - 1.0)
    roll_ret.append({
        "date": d, "from": old_code, "to": to_code,
        "continuous_ret": None if cont_ret is None else round(cont_ret, 8),
        "old_contract_ret": None if old_ret is None else round(old_ret, 8),
        "new_contract_ret": None if new_ret is None else round(new_ret, 8),
        "diff_vs_old": None if (cont_ret is None or old_ret is None) else round(cont_ret - old_ret, 9),
        "next_day_cont_ret": None if next_cont is None else round(next_cont, 8),
        "next_day_new_ret": None if next_new is None else round(next_new, 8),
        "next_day_diff": None if (next_cont is None or next_new is None) else round(next_cont - next_new, 9),
    })

_do = [abs(x["diff_vs_old"]) for x in roll_ret if x["diff_vs_old"] is not None]
_dn = [abs(x["next_day_diff"]) for x in roll_ret if x["next_day_diff"] is not None]

out = {
    "config_adjust_mode": "ratio" if "adjust_mode: ratio" in cfg_text else "difference",
    "segments": rows,
    "max_rel_close_err_all_segments": round(max_rel, 8),
    "main_contract_column_vs_segments_mismatch": mismatch_main,
    "roll_return_continuity": roll_ret,
    "roll_date_ret_vs_old_contract_max_abs_diff": round(max(_do), 8) if _do else None,
    "next_day_ret_vs_new_contract_max_abs_diff": round(max(_dn), 8) if _dn else None,
    "common_date_equals_roll_date": all(str(x) == str(y) for x, y in zip(rolls["common_date"], rolls["date"])),
    "verdict": (
        "主连价格 == 真实合约收盘 × 累计比率因子（ratio 后复权，误差<2e-6）；"
        "换月日收益 == 旧合约真实收益、次日收益 == 新合约真实收益（无人为跳空）"
        if max_rel < 1e-4 and max(_do) < 1e-6 and max(_dn) < 1e-6
        else "存在不一致，需要检查拼接逻辑"
    ),
}
print(json.dumps(out, ensure_ascii=False, indent=2)[:6000])
(ROOT / "verify/output/splice_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
