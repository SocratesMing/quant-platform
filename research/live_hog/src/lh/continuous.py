"""自建生猪（LH）后复权主连连续合约。

新浪「LH0 主力连续」在换月处直接拼接，会出现 10%+ 的假跳空（生猪主力换月价差较大）。
本模块按真实合约持仓量选主力，用换月日新/旧合约收盘价比率做后复权，得到收益连续的
交易价格序列；同时保留 main_contract 与 roll 标记，便于审计。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .data import DAILY_COLS, fetch_contract, normalize_daily, now_cn, save_daily_csv

LOG = logging.getLogger(__name__)
MONTHS = (1, 3, 5, 7, 9, 11)
DEFAULT_START = "2021-02-01"


def contract_codes(start_year: int = 2021, end_year: int | None = None) -> list[str]:
    end_year = end_year or now_cn().year + 1
    return [f"LH{y % 100:02d}{m:02d}" for y in range(start_year, end_year + 1) for m in MONTHS]


def load_contract_map(
    cache_dir: str | Path,
    refresh_live: bool = False,
    start_year: int = 2021,
) -> dict[str, pd.DataFrame]:
    cache_dir = Path(cache_dir)
    today = pd.Timestamp(now_cn().strftime("%Y-%m-%d"))
    contracts: dict[str, pd.DataFrame] = {}
    for code in contract_codes(start_year):
        path = cache_dir / f"{code}.csv"
        if not path.exists():
            df = fetch_contract(code, cache_dir)
        else:
            df = normalize_daily(pd.read_csv(path))
            if len(df) and refresh_live and (today - pd.Timestamp(df["date"].iloc[-1])).days <= 10:
                df = fetch_contract(code, cache_dir, force=True)
        if len(df) >= 30:
            contracts[code] = df
    return contracts


def _common_close(
    contracts: dict[str, pd.DataFrame], old: str, new: str, target_date: str
) -> tuple[str, float, float] | None:
    od, nd = contracts.get(old), contracts.get(new)
    if od is None or nd is None:
        return None
    merged = od[["date", "close"]].merge(nd[["date", "close"]], on="date", suffixes=("_old", "_new"))
    if merged.empty:
        return None
    target = pd.Timestamp(target_date)
    idx = (pd.to_datetime(merged["date"]) - target).abs().idxmin()
    row = merged.loc[idx]
    return str(row["date"]), float(row["close_old"]), float(row["close_new"])


def select_main_contracts(
    contracts: dict[str, pd.DataFrame], start_date: str = DEFAULT_START
) -> pd.DataFrame:
    frames = []
    for code, df in contracts.items():
        sub = df[df["date"] >= start_date][["date", "hold", "volume"]].copy()
        if len(sub) == 0:
            continue
        sub["code"] = code
        sub["last_date"] = df["date"].iloc[-1]
        frames.append(sub)
    allrows = pd.concat(frames, ignore_index=True)
    allrows["hold"] = pd.to_numeric(allrows["hold"], errors="coerce").fillna(0.0)
    allrows["volume"] = pd.to_numeric(allrows["volume"], errors="coerce").fillna(0.0)
    allrows["last_ts"] = pd.to_datetime(allrows["last_date"])
    allrows["ts"] = pd.to_datetime(allrows["date"])

    selected: list[dict[str, Any]] = []
    current: str | None = None
    pending: tuple[str, int] | None = None
    for d in sorted(allrows["date"].unique()):
        day = allrows[allrows["date"] == d].copy()
        # 生猪进入交割月流动性骤降，提前 15 天不再作为主力
        day = day[(day["last_ts"] - day["ts"]).dt.days > 15]
        if day.empty:
            selected.append({"date": d, "main_contract": current, "roll": 0})
            continue
        day = day.sort_values(["hold", "volume"], ascending=False)
        best = str(day["code"].iloc[0])
        if current is None or current not in set(day["code"]):
            current = best
            pending = None
        elif best != current:
            cur_hold = float(day.loc[day["code"] == current, "hold"].iloc[0])
            best_hold = float(day.loc[day["code"] == best, "hold"].iloc[0])
            if best_hold > cur_hold * 1.05:
                pending = (best, pending[1] + 1 if pending and pending[0] == best else 1)
                if pending[1] >= 2:
                    current = best
                    pending = None
            else:
                pending = None
        selected.append({"date": d, "main_contract": current, "roll": 0})

    sel = pd.DataFrame(selected)
    if sel.empty:
        return sel
    sel["prev"] = sel["main_contract"].shift(1)
    sel["roll"] = (sel["prev"].notna() & (sel["main_contract"] != sel["prev"])).astype(int)
    return sel[["date", "main_contract", "prev", "roll"]]


def splice_back_adjusted(
    contracts: dict[str, pd.DataFrame],
    selection: pd.DataFrame,
    start_date: str = DEFAULT_START,
    adjust_mode: str = "ratio",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    sel = selection.copy()
    sel["seg"] = (sel["roll"] == 1).cumsum()
    nseg = int(sel["seg"].max())
    seg_codes = {seg: str(sel[sel["seg"] == seg]["main_contract"].iloc[0]) for seg in range(nseg + 1)}

    ratios: dict[int, float] = {}
    gaps: dict[int, float] = {}
    rolls: list[dict[str, Any]] = []
    for seg in range(nseg):
        old_code, new_code = seg_codes[seg], seg_codes[seg + 1]
        switch_date = str(sel[sel["seg"] == seg + 1]["date"].iloc[0])
        common = _common_close(contracts, old_code, new_code, switch_date)
        ratio, gap, common_date = 1.0, 0.0, ""
        if common is not None:
            common_date, old_px, new_px = common
            ratio = new_px / old_px if old_px > 0 else 1.0
            gap = new_px - old_px
        ratios[seg] = ratio
        gaps[seg] = gap
        rolls.append(
            {
                "date": switch_date,
                "from": old_code,
                "to": new_code,
                "ratio": round(ratio, 6),
                "gap": round(gap, 2),
                "common_date": common_date,
            }
        )

    cum: dict[int, float] = {}
    offsets: dict[int, float] = {}
    factor, offset = 1.0, 0.0
    for seg in range(nseg, -1, -1):
        cum[seg] = factor
        offsets[seg] = offset
        if seg > 0:
            factor *= ratios.get(seg - 1, 1.0)
            offset += gaps.get(seg - 1, 0.0)

    frames = []
    for seg in range(nseg + 1):
        code = seg_codes[seg]
        raw = contracts[code]
        part_dates = set(sel[sel["seg"] == seg]["date"].tolist())
        raw = raw[raw["date"].isin(part_dates) & (raw["date"] >= start_date)].copy()
        if raw.empty:
            continue
        if adjust_mode == "ratio":
            for col in ["open", "high", "low", "close"]:
                raw[col] = pd.to_numeric(raw[col], errors="coerce") * cum.get(seg, 1.0)
        else:
            off = offsets.get(seg, 0.0)
            for col in ["open", "high", "low", "close"]:
                raw[col] = pd.to_numeric(raw[col], errors="coerce") + off
        raw["main_contract"] = code
        raw["roll"] = 0
        frames.append(raw)

    if not frames:
        return pd.DataFrame(columns=DAILY_COLS + ["main_contract", "roll"]), pd.DataFrame(rolls)

    cont = pd.concat(frames, ignore_index=True)
    cont = cont.sort_values("date").drop_duplicates(subset="date", keep="last").reset_index(drop=True)
    roll_dates = set(sel.loc[sel["roll"] == 1, "date"].tolist())
    cont["roll"] = cont["date"].isin(roll_dates).astype(int)
    return cont[DAILY_COLS + ["main_contract", "roll"]].reset_index(drop=True), pd.DataFrame(rolls)


def build_continuous(
    cache_dir: str | Path,
    out_csv: str | Path,
    rolls_csv: str | Path | None = None,
    start_date: str = DEFAULT_START,
    refresh_live: bool = False,
    adjust_mode: str = "ratio",
) -> tuple[pd.DataFrame, dict[str, Any]]:
    contracts = load_contract_map(cache_dir, refresh_live=refresh_live)
    if not contracts:
        raise RuntimeError("没有可用生猪合约数据")
    selection = select_main_contracts(contracts, start_date)
    cont, rolls = splice_back_adjusted(contracts, selection, start_date, adjust_mode)
    save_daily_csv(cont, out_csv)
    if rolls_csv:
        p = Path(rolls_csv)
        p.parent.mkdir(parents=True, exist_ok=True)
        rolls.to_csv(p, index=False, encoding="utf-8")
    close = cont["close"].to_numpy(float)
    ret = np.diff(close) / close[:-1]
    summary = {
        "contracts": len(contracts),
        "rows": int(len(cont)),
        "start": cont["date"].iloc[0],
        "end": cont["date"].iloc[-1],
        "rolls": int(len(rolls)),
        "adjust_mode": adjust_mode,
        "abnormal_returns_gt8pct": int((np.abs(ret) > 0.08).sum()),
        "min_price": round(float(np.nanmin(close)), 1),
        "main_now": str(cont["main_contract"].iloc[-1]),
        "last_close": float(cont["close"].iloc[-1]),
    }
    return cont, summary


def load_continuous(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=DAILY_COLS + ["main_contract", "roll"])
    raw = pd.read_csv(p)
    df = normalize_daily(raw)
    # normalize_daily 只保留标准 OHLCV 列，这里把主力和换月标记按日期合并回来
    extra_cols = [c for c in ("main_contract", "roll") if c in raw.columns]
    if extra_cols:
        extra = raw[["date", *extra_cols]].copy()
        extra["date"] = pd.to_datetime(extra["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        extra = extra.drop_duplicates(subset="date", keep="last")
        df = df.merge(extra, on="date", how="left")
    if "main_contract" not in df.columns:
        df["main_contract"] = ""
    if "roll" not in df.columns:
        df["roll"] = 0
    df["main_contract"] = df["main_contract"].fillna("").astype(str)
    df["roll"] = pd.to_numeric(df["roll"], errors="coerce").fillna(0).astype(int)
    return df
