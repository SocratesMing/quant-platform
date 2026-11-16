"""自建白糖主连（后复权）连续合约。

为什么不用现成主连：新浪「SR0 主力连续」在换月处直接拼接，且存在个别异常价
（例如 2014-10-08、2023-12-11 出现单日 10%+ 的跳空），直接回测会制造虚假盈亏。
本模块用 26 个真实合约（SR2005 起）按持仓量选主力、按换月价差做比率后复权拼接，
得到价格连续、收益可比的连续合约，同时保留主力合约代码与换月记录，便于审计。

处理流程：
1. 下载 / 缓存每个真实合约的日线（M{y}{mm}.csv，mm ∈ 1/3/5/7/9/11）；
2. 逐日选主力：到期前 15 个自然日内不选，持仓量最大者为主力；带 5% 缓冲与 2 日确认，
   避免频繁换月；
3. 换月时按「新合约收盘 / 旧合约收盘」计算比率，对更早的历史价格整体缩放（后复权）；
4. 输出连续日线：date/open/high/low/close/volume/hold/settle/main_contract/roll。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import get, project_path
from .data import DAILY_COLS, fetch_sina_main, now_cn, normalize_daily, save_daily_csv, _retry_call

LOG = logging.getLogger(__name__)

MONTHS = (1, 3, 5, 7, 9, 11)
DEFAULT_START = "2019-06-03"


def contract_codes(start_year: int = 2019, end_year: int | None = None) -> list[str]:
    end_year = end_year or now_cn().year + 1
    codes = []
    for y in range(start_year, end_year + 1):
        for m in MONTHS:
            codes.append(f"SR{y % 100:02d}{m:02d}")
    return codes


def fetch_contract(code: str, cache_dir: str | Path, force: bool = False) -> pd.DataFrame:
    """下载 / 读取单个真实合约日线。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{code}.csv"
    if path.exists() and not force:
        df = pd.read_csv(path)
        df = normalize_daily(df)
        if len(df):
            return df
    import akshare as ak

    def _fetch() -> pd.DataFrame:
        raw = ak.futures_zh_daily_sina(symbol=code)
        if raw is None or len(raw) == 0:
            raise RuntimeError(f"{code} 返回空数据")
        return normalize_daily(raw)

    try:
        df = _retry_call(_fetch, attempts=2, delay=1.5, desc=f"{code} 日线")
    except Exception as exc:  # noqa: BLE001
        LOG.warning("下载合约 %s 失败：%s", code, exc)
        return pd.DataFrame(columns=DAILY_COLS)
    save_daily_csv(df, path)
    return df


def load_contract_map(cache_dir: str | Path, refresh_live: bool = False, start_year: int = 2018) -> dict[str, pd.DataFrame]:
    """读取 / 下载全部合约数据。refresh_live=True 时刷新仍在交易的最新合约。"""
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
    """取旧/新合约在换月日（或最近交易日）的收盘价，用于计算复权价差/比率。"""
    od = contracts.get(old)
    nd = contracts.get(new)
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
    """逐日选主力合约（持仓量最大，含缓冲与确认机制）。返回 date/main_contract 表。"""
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
    dates = sorted(allrows["date"].unique())
    selected: list[dict[str, Any]] = []
    current: str | None = None
    pending: tuple[str, int] | None = None
    for d in dates:
        day = allrows[allrows["date"] == d].copy()
        # 只考虑距离最后交易日 > 15 天的合约，避免进入交割月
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
    adjust_mode: str = "difference",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按换月价差（difference，默认，保留元/吨价格变动）或比率（ratio）拼接连续合约。"""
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
        ratio = 1.0
        gap = 0.0
        common_date = ""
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

    # 从最新段向最早段累计复权因子 / 价差（最新段为 1 / 0，即现价真实）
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
    cont = cont[DAILY_COLS + ["main_contract", "roll"]].reset_index(drop=True)
    return cont, pd.DataFrame(rolls)


def build_continuous(
    cache_dir: str | Path,
    out_csv: str | Path,
    rolls_csv: str | Path | None = None,
    start_date: str = DEFAULT_START,
    refresh_live: bool = False,
    adjust_mode: str = "difference",
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """构建并保存后复权连续合约。返回 (连续合约, 摘要)。"""
    contracts = load_contract_map(cache_dir, refresh_live=refresh_live)
    if not contracts:
        raise RuntimeError("没有可用合约数据，无法构建连续合约")
    selection = select_main_contracts(contracts, start_date)
    cont, rolls = splice_back_adjusted(contracts, selection, start_date, adjust_mode=adjust_mode)
    save_daily_csv(cont, out_csv)
    if rolls_csv:
        p = Path(rolls_csv)
        p.parent.mkdir(parents=True, exist_ok=True)
        rolls.to_csv(p, index=False, encoding="utf-8")
    # 质量检查：后复权后不应再出现真实涨跌停之外的单日跳空
    close = cont["close"].to_numpy(float)
    ret = np.diff(close) / close[:-1]
    big = int((np.abs(ret) > 0.08).sum())
    summary = {
        "contracts": len(contracts),
        "rows": int(len(cont)),
        "start": cont["date"].iloc[0],
        "end": cont["date"].iloc[-1],
        "rolls": int(len(rolls)),
        "adjust_mode": adjust_mode,
        "abnormal_returns_gt8pct": big,
        "min_price": round(float(np.nanmin(close)), 1),
        "main_now": str(cont["main_contract"].iloc[-1]),
        "last_close": float(cont["close"].iloc[-1]),
    }
    return cont, summary


def load_continuous(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=DAILY_COLS + ["main_contract", "roll"])
    df = pd.read_csv(p)
    if "date" not in df.columns:
        return pd.DataFrame(columns=DAILY_COLS + ["main_contract", "roll"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in DAILY_COLS[1:]:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["date", "open", "high", "low", "close"])
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    df["main_contract"] = df.get("main_contract", "").fillna("").astype(str)
    df["roll"] = pd.to_numeric(df.get("roll", 0), errors="coerce").fillna(0).astype(int)
    df = (
        df[DAILY_COLS + ["main_contract", "roll"]]
        .sort_values("date")
        .drop_duplicates(subset="date", keep="last")
        .reset_index(drop=True)
    )
    return df


def refresh_continuous(
    cfg: dict[str, Any],
    *,
    end_date: str | None = None,
    cache_dir: str | Path | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """日常刷新：只补当前主力合约的新日线；若检测到换月则整体重建。"""
    data_cfg = cfg["data"]
    cont_path = project_path(data_cfg["continuous_csv"])
    cdir = Path(cache_dir) if cache_dir else project_path(data_cfg["contract_cache_dir"])
    cont = load_continuous(cont_path)
    info: dict[str, Any] = {"ok": False, "added": 0, "rebuilt": False, "error": None}
    if len(cont) == 0:
        cont, summary = build_continuous(
            cdir, cont_path, project_path(data_cfg["rolls_csv"]),
            adjust_mode=data_cfg.get("adjust_mode", "difference"),
        )
        info.update(ok=True, rebuilt=True, **summary)
        return cont, info

    last_date = str(cont["date"].iloc[-1])
    main = str(cont["main_contract"].iloc[-1])
    # 1) 补当前主力合约
    try:
        live = fetch_contract(main, cdir, force=True)
        if len(live):
            new = live[live["date"] > last_date]
            if len(new):
                add = new.copy()
                for col in ["open", "high", "low", "close"]:
                    add[col] = pd.to_numeric(add[col], errors="coerce")
                add["main_contract"] = main
                add["roll"] = 0
                cont = pd.concat([cont, add[DAILY_COLS + ["main_contract", "roll"]]], ignore_index=True)
                cont = cont.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
                save_daily_csv(cont, cont_path)
                info["added"] = int(len(new))
        info["ok"] = True
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
        LOG.warning("刷新连续合约失败：%s", info["error"])
        return cont, info

    # 2) 换月检测：用新浪 SR0 主连的最后收盘价与当前主力真实合约比较
    try:
        m0 = fetch_sina_main(cfg.get("symbol", "M0"), (pd.Timestamp(last_date) - pd.Timedelta(days=10)).strftime("%Y%m%d"),
                             (end_date or now_cn().strftime("%Y-%m-%d")))
        common = m0.merge(cont[["date", "close"]], on="date", suffixes=("_m0", "_cont")).tail(1)
        if len(common):
            diff = abs(float(common["close_m0"].iloc[0]) - float(common["close_cont"].iloc[0]))
            if diff / max(float(common["close_cont"].iloc[0]), 1.0) > 0.005:
                LOG.info("检测到主力换月（SR0 与 %s 价差 %.1f），重建连续合约", main, diff)
                cont, summary = build_continuous(
                    cdir, cont_path, project_path(data_cfg["rolls_csv"]),
                    refresh_live=True,
                    adjust_mode=data_cfg.get("adjust_mode", "difference"),
                )
                info.update(rebuilt=True, **summary)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("换月检测失败（忽略）：%s", exc)
    info["rows"] = int(len(cont))
    info["last"] = str(cont["date"].iloc[-1])
    return cont, info
