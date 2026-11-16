"""抓取东财期货库存（近似仓单/库存）数据，保存 inventory.csv（长表 + 当前信号）。"""

from __future__ import annotations

from pathlib import Path

import akshare as ak
import pandas as pd

BASE = Path(__file__).resolve().parent
FEES = BASE.parent / "futures_margin" / "fees.csv"
OUT = BASE / "inventory.csv"
OUT_CUR = BASE / "inventory_current.csv"

# 品种代码 -> 东财库存名称（无效名称会被跳过）
NAME_MAP = {
    "cu": "沪铜", "al": "沪铝", "zn": "沪锌", "pb": "沪铅", "ni": "沪镍", "sn": "沪锡",
    "au": "沪金", "ag": "沪银", "rb": "螺纹钢", "hc": "热卷", "ss": "不锈钢",
    "ru": "橡胶", "bu": "沥青", "fu": "燃料油", "sp": "纸浆", "ao": "氧化铝",
    "br": "丁二烯橡胶", "ad": "铝合金",
    "a": "豆一", "b": "豆二", "m": "豆粕", "y": "豆油", "p": "棕榈油", "c": "玉米",
    "cs": "玉米淀粉", "i": "铁矿石", "j": "焦炭", "jm": "焦煤", "jd": "鸡蛋",
    "lh": "生猪", "l": "聚乙烯", "pp": "聚丙烯", "v": "聚氯乙烯", "eg": "乙二醇",
    "eb": "苯乙烯", "pg": "液化石油气", "rr": "粳米", "lg": "原木", "bz": "纯苯",
    "fb": "纤维板", "bb": "胶合板",
    "SR": "白糖", "CF": "棉花", "CY": "棉纱", "TA": "PTA", "MA": "甲醇", "FG": "玻璃",
    "SA": "纯碱", "UR": "尿素", "OI": "菜籽油", "RM": "菜粕", "PF": "短纤",
    "PX": "对二甲苯", "SH": "烧碱", "AP": "苹果", "CJ": "红枣", "SF": "硅铁",
    "SM": "锰硅", "PK": "花生", "PR": "瓶片", "PL": "丙烯", "RS": "油菜籽",
    "ZC": "动力煤", "JR": "粳稻", "RI": "早籼稻", "WH": "强麦", "PM": "普麦",
    "bc": "国际铜", "nr": "20号胶", "sc": "原油", "lu": "低硫燃料油", "ec": "集运欧线",
    "si": "工业硅", "lc": "碳酸锂", "ps": "多晶硅", "pt": "铂", "pd": "钯",
}


def main() -> None:
    fees = pd.read_csv(FEES)
    fees.columns = [c.strip() for c in fees.columns]
    fees["持仓量"] = pd.to_numeric(fees["持仓量"], errors="coerce")
    main_df = (
        fees.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
    )
    main_df = main_df[main_df["持仓量"] > 0]
    codes = set(main_df["品种代码"].astype(str))

    frames, cur_rows, ok, fail = [], [], [], []
    for code, name in NAME_MAP.items():
        if code not in codes:
            continue
        try:
            df = ak.futures_inventory_em(symbol=name)
            if df is None or df.empty:
                fail.append(code)
                continue
            df = df[["日期", "库存"]].copy()
            df.columns = ["date", "inventory"]
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df["code"] = code
            frames.append(df)
            s = df.sort_values("date")["inventory"].astype(float)
            last = s.iloc[-1]
            chg20 = last / s.iloc[-21] - 1 if len(s) > 21 and s.iloc[-21] else None
            pct = float((s <= last).mean())
            cur_rows.append(
                {
                    "code": code,
                    "name": name,
                    "inventory": last,
                    "chg20_pct": chg20,
                    "percentile_3m": pct,
                    "date": df["date"].max(),
                }
            )
            ok.append(code)
        except Exception:
            fail.append(code)

    if frames:
        all_df = pd.concat(frames, ignore_index=True)
        all_df.to_csv(OUT, index=False, encoding="utf-8-sig")
        pd.DataFrame(cur_rows).to_csv(OUT_CUR, index=False, encoding="utf-8-sig")
        print("ok", len(ok), "fail", len(fail), fail)
        print("written", OUT, OUT_CUR)
    else:
        print("no data")


if __name__ == "__main__":
    main()
