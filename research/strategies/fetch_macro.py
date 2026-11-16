"""抓取宏观月度数据（PMI / CPI / PPI / M2），保存为 macro.csv。"""

from __future__ import annotations

import re
from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
OUT = BASE / "macro.csv"


def month_to_date(s: str) -> pd.Timestamp:
    m = re.match(r"(\d{4})年(\d{2})月份?", str(s))
    if not m:
        raise ValueError(s)
    return pd.Timestamp(year=int(m.group(1)), month=int(m.group(2)), day=1) + pd.offsets.MonthEnd(0)


def main() -> None:
    pmi = ak.macro_china_pmi()[["月份", "制造业-指数"]].rename(
        columns={"制造业-指数": "pmi"}
    )
    cpi = ak.macro_china_cpi()[["月份", "全国-同比增长"]].rename(
        columns={"全国-同比增长": "cpi_yoy"}
    )
    ppi = ak.macro_china_ppi()[["月份", "当月同比增长"]].rename(
        columns={"当月同比增长": "ppi_yoy"}
    )
    m2 = ak.macro_china_money_supply()[["月份", "货币和准货币(M2)-同比增长"]].rename(
        columns={"货币和准货币(M2)-同比增长": "m2_yoy"}
    )
    for df in (pmi, cpi, ppi, m2):
        df["date"] = df["月份"].map(month_to_date)
        df.drop(columns=["月份"], inplace=True)
    out = pmi.merge(cpi, on="date", how="outer").merge(ppi, on="date", how="outer").merge(m2, on="date", how="outer")
    out = out.sort_values("date").reset_index(drop=True)
    out.to_csv(OUT, index=False, encoding="utf-8-sig")
    print("written", OUT, out.shape)
    print(out.tail(6).to_string(index=False))


if __name__ == "__main__":
    main()
