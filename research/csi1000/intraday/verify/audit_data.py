"""独立审计：三时点日内数据的时间对齐与一致性（不 import 研究者代码）。

检查项：
1. raw 5m 的 bar 时间标签语义、每日 bar 数、重复/缺失日期；
2. 用 raw 5m 独立重建 open_0930 / price_1130 / open_1300 / price_1455 / close_1500 / 量额，
   与 decision_points_*.csv 逐日对照；
3. 重叠区间与 v1 日频前复权 OHLC 对照（close_1500=close, open_0930=open）；
4. 价格单调性/异常值/停牌日/集合竞价量假设等数据风险。

输出：verify/data_audit_results.json + 控制台表格。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]          # research/csi1000
INTRA = ROOT / "intraday"
DATA = INTRA / "data"
OUT = INTRA / "verify"
OUT.mkdir(parents=True, exist_ok=True)

V1_ETF = ROOT / "data" / "csi1000_etf_512100_qfq.csv"
V1_159845 = ROOT / "data" / "csi1000_etf_159845_raw.csv"

result: dict = {}


def load_raw(sym: str) -> pd.DataFrame:
    df = pd.read_csv(DATA / f"raw_{sym}_5m.csv")
    df["datetime"] = pd.to_datetime(df["datetime"])
    df["date"] = df["datetime"].dt.normalize()
    df["hm"] = df["datetime"].dt.strftime("%H:%M")
    return df


def rebuild_decisions(raw: pd.DataFrame) -> pd.DataFrame:
    """只按 bar 的时间语义重建决策点，不使用 decision_points 文件。"""
    rows = []
    for date, g in raw.groupby("date", sort=True):
        g = g.sort_values("datetime")
        hm = g["hm"].tolist()
        rows.append(
            {
                "date": date,
                "n_bars": len(g),
                "first_hm": hm[0],
                "last_hm": hm[-1],
                "open_0930": g["open"].iloc[0],
                "price_1130": g.loc[g["hm"] == "11:30", "close"].iloc[0]
                if (g["hm"] == "11:30").any() else np.nan,
                "open_1300": g.loc[g["hm"] == "13:05", "open"].iloc[0]
                if (g["hm"] == "13:05").any() else np.nan,
                "price_1455_bar_close": g.loc[g["hm"] == "14:55", "close"].iloc[0]
                if (g["hm"] == "14:55").any() else np.nan,
                "price_1455_next_open": g.loc[g["hm"] == "15:00", "open"].iloc[0]
                if (g["hm"] == "15:00").any() else np.nan,
                "close_1500": g["close"].iloc[-1],
                "vol_5m_sum": g["vol"].sum(),
                "amount_5m_sum": g["amount"].sum(),
                "day_high": g["high"].max(),
                "day_low": g["low"].min(),
            }
        )
    return pd.DataFrame(rows)


def cmp_col(dec: pd.DataFrame, reb: pd.DataFrame, col: str, tol: float = 1e-6) -> dict:
    m = dec[["date", col]].merge(reb[["date", col]], on="date", suffixes=("_dec", "_reb"))
    both = m.dropna(subset=[f"{col}_dec", f"{col}_reb"])
    diff = (both[f"{col}_dec"] - both[f"{col}_reb"]).abs()
    return {
        "col": col,
        "n": int(len(both)),
        "max_abs_diff": float(diff.max()) if len(both) else None,
        "n_diff_gt_tol": int((diff > tol).sum()) if len(both) else 0,
        "first_diff_dates": [
            str(d.date()) for d in both.loc[diff > tol, "date"].head(5).tolist()
        ],
    }


def main() -> None:
    summary: dict = {}
    for sym in ["512100", "159845", "000852"]:
        raw = load_raw(sym)
        dec = pd.read_csv(DATA / f"decision_points_{sym}.csv", parse_dates=["date"])
        reb = rebuild_decisions(raw)

        rec: dict = {
            "raw_rows": int(len(raw)),
            "raw_start": str(raw["datetime"].min()),
            "raw_end": str(raw["datetime"].max()),
            "decision_rows": int(len(dec)),
            "decision_start": str(dec["date"].min().date()),
            "decision_end": str(dec["date"].max().date()),
            "n_unique_days_raw": int(raw["date"].nunique()),
            "n_unique_days_dec": int(dec["date"].nunique()),
            "bars_per_day_counts": {str(k): int(v) for k, v in reb["n_bars"].value_counts().items()},
            "first_bar_labels": sorted(raw["hm"].unique())[:3],
            "morning_bar_count": int(raw[raw["hm"] <= "11:30"]["hm"].nunique()),
            "afternoon_bar_count": int(raw[raw["hm"] >= "13:05"]["hm"].nunique()),
            "missing_1130_bars": int((reb["price_1130"].isna()).sum()),
            "missing_1305_bars": int((reb["open_1300"].isna()).sum()),
            "missing_1455_bars": int((reb["price_1455_bar_close"].isna()).sum()),
            "dup_raw_timestamps": int(raw["datetime"].duplicated().sum()),
            "raw_days_not_in_dec": int(len(set(raw["date"]) - set(dec["date"]))),
            "dec_days_not_in_raw": int(len(set(dec["date"]) - set(raw["date"]))),
        }
        # 用 14:55 bar 收盘重建 price_1455（并对照 15:00 bar 开盘，二者理论上同为 14:55 时刻）
        rec["price1455_barclose_vs_nextopen_maxdiff"] = float(
            (reb["price_1455_bar_close"] - reb["price_1455_next_open"]).abs().max()
        )
        reb["price_1455"] = reb["price_1455_bar_close"]
        reb["bars"] = reb["n_bars"]
        # 对照 decision 文件
        rec["cmp"] = [
            cmp_col(dec, reb, c)
            for c in [
                "open_0930",
                "price_1130",
                "open_1300",
                "price_1455",
                "close_1500",
                "vol_5m_sum",
                "amount_5m_sum",
                "bars",
            ]
        ]
        # decision 自身内部一致性：1130 与 1300 差、1455 与 1500 差
        rec["intraday_gap_stats"] = {
            "abs(price_1130-open_1300)_median": float((dec["price_1130"] - dec["open_1300"]).abs().median()),
            "abs(price_1455-close_1500)_median": float((dec["price_1455"] - dec["close_1500"]).abs().median()),
        }
        # 与 v1 日频对照（512100 用 qfq；159845 用 raw）
        v1path = V1_ETF if sym == "512100" else (V1_159845 if sym == "159845" else None)
        if v1path is not None and v1path.exists():
            v1 = pd.read_csv(v1path, parse_dates=["date"])
            mm = dec.merge(v1, on="date", how="inner")
            if len(mm):
                rec["vs_v1_daily"] = {
                    "n_overlap": int(len(mm)),
                    "open_max_abs_diff": float((mm["open_0930"] - mm["open"]).abs().max()),
                    "close_max_abs_diff": float((mm["close_1500"] - mm["close"]).abs().max()),
                    "n_open_diff_gt_1e-6": int(((mm["open_0930"] - mm["open"]).abs() > 1e-6).sum()),
                    "n_close_diff_gt_1e-6": int(((mm["close_1500"] - mm["close"]).abs() > 1e-6).sum()),
                    "overlap_start": str(mm["date"].min().date()),
                    "overlap_end": str(mm["date"].max().date()),
                }
                if len(mm) < len(dec):
                    rec["vs_v1_daily"]["dec_days_not_in_v1"] = int(len(dec) - len(mm))
        # 异常值
        rec["sanity"] = {
            "any_nonpositive_price": bool((dec[["open_0930", "price_1130", "open_1300", "price_1455", "close_1500"]] <= 0).any().any()),
            "max_intraday_abs_move_pct": float(
                (dec[["open_0930", "price_1130", "open_1300", "price_1455", "close_1500"]].max(axis=1)
                 / dec[["open_0930", "price_1130", "open_1300", "price_1455", "close_1500"]].min(axis=1) - 1).max() * 100
            ),
        }
        summary[sym] = rec
        print(f"\n===== {sym} =====")
        print(json.dumps({k: v for k, v in rec.items() if k != "cmp"}, ensure_ascii=False, indent=1))
        for c in rec["cmp"]:
            print("  cmp", c)

    result.update(summary)

    # 交易日历覆盖：decision 日期是否与 v1 qfq 交易日一致（512100）
    dec512 = pd.read_csv(DATA / "decision_points_512100.csv", parse_dates=["date"])
    v1 = pd.read_csv(V1_ETF, parse_dates=["date"])
    v1w = v1[(v1["date"] >= dec512["date"].min()) & (v1["date"] <= dec512["date"].max())]
    cal = {
        "v1_trading_days_in_window": int(len(v1w)),
        "decision_days": int(len(dec512)),
        "v1_days_missing_in_decision": int(len(set(v1w["date"]) - set(dec512["date"]))),
        "decision_days_not_in_v1": int(len(set(dec512["date"]) - set(v1w["date"]))),
    }
    print("\n交易日历对照(512100)：", cal)
    result["calendar_512100"] = cal

    (OUT / "data_audit_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print("\nwrote", OUT / "data_audit_results.json")


if __name__ == "__main__":
    main()
