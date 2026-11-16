# -*- coding: utf-8 -*-
"""豆粕基本面因子（P0 观察层）。

职责
----
1. 抓取并缓存免费可获得的基本面序列到 ``data/fundamentals/*.csv``；
2. 每条序列同时记录 ``date``（统计期）与 ``publish_date``（实际可得日），
   为后续做“按发布日滞后对齐”提供基础，避免未来函数；
3. 计算基本面读数与历史分位，生成 ``output/tuning/fundamentals_snapshot.json``
   与 Markdown 仪表盘。

重要原则
--------
- 本模块 **不参与信号生成**，四类信号（空仓/做多/做空/持仓不动）仍由
  ``src/sm/daily.py`` 的价格类模型给出；基本面只作为 P0 观察层展示。
- 网络失败时回退本地缓存；缓存缺失则返回缺失值并记录 data_quality，
  绝不用未来数据填充。
- 日频数据（现货/基差/库存/养殖）的 publish_date 一律取“统计日 + 1 天”，
  周频数据取“统计日 + 7 天”，月频数据取“统计日 + 35 天”（保守估计）。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
FUND_DIR = ROOT / "data" / "fundamentals"
OUT_TUNING = ROOT / "output" / "tuning"
OUT_REPORTS = ROOT / "output" / "reports"

# 现货表里与豆粕/压榨相关的品种：豆粕、菜粕、豆油、玉米、豆一
SPOT_SYMBOLS = ["M", "RM", "Y", "C", "A"]
SPOT_CN = {"M": "豆粕", "RM": "菜粕", "Y": "豆油", "C": "玉米", "A": "豆一"}

# 默认回看窗口（自然日）：约 1.5 年，用于分位计算
DEFAULT_LOOKBACK_DAYS = 550

# 每头生猪出栏体重（kg），用于养殖利润估算；仅作口径说明
HOG_WEIGHT_KG = 120.0


# ---------------------------------------------------------------------------
# 基础 I/O
# ---------------------------------------------------------------------------
def _fund_dir(fund_dir: Path | None = None) -> Path:
    d = Path(fund_dir) if fund_dir is not None else FUND_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(name: str, fund_dir: Path | None = None) -> Path:
    return _fund_dir(fund_dir) / f"{name}.csv"


def _next_day(d: date, days: int = 1) -> date:
    return d + timedelta(days=days)


def _write(name: str, df: pd.DataFrame, fund_dir: Path | None = None,
           subset: list[str] | None = None) -> Path:
    p = _path(name, fund_dir)
    df = df.copy()
    for col in ("date", "publish_date"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col]).dt.strftime("%Y-%m-%d")
    if "date" in df.columns:
        df = df.sort_values("date")
    df = df.drop_duplicates(subset=subset or ["date"], keep="last")
    df.to_csv(p, index=False, encoding="utf-8-sig")
    return p


def read_cache(name: str, fund_dir: Path | None = None) -> pd.DataFrame | None:
    """读取本地缓存；不存在返回 None。"""
    p = _path(name, fund_dir)
    if not p.exists():
        return None
    try:
        df = pd.read_csv(p, encoding="utf-8-sig")
    except Exception:
        return None
    if df.empty:
        return None
    for col in ("date", "publish_date"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
    return df


# ---------------------------------------------------------------------------
# 抓取：现货/基差复合表（M/RM/Y/C/A）
# ---------------------------------------------------------------------------
def fetch_spot_complex(start: date, end: date) -> pd.DataFrame:
    """抓取区间内多品种现货价/基差（akshare 东财/生意社口径）。"""
    import warnings

    import akshare as ak

    with warnings.catch_warnings():
        # akshare 会对每个非交易日发 UserWarning，批量抓取时静音
        warnings.filterwarnings("ignore", message=".*非交易日.*")
        raw = ak.futures_spot_price_daily(
            start_day=start.strftime("%Y%m%d"), end_day=end.strftime("%Y%m%d")
        )
    if raw is None or raw.empty:
        return pd.DataFrame()
    df = raw[raw["symbol"].isin(SPOT_SYMBOLS)].copy()
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"], format="%Y%m%d", errors="coerce").dt.date
    df = df.dropna(subset=["date"])
    df = df.rename(
        columns={
            "dominant_contract": "dom_contract",
            "dominant_contract_price": "dom_price",
            "dominant_month": "dom_month",
        }
    )
    keep = [
        "date", "symbol", "spot_price", "dom_contract", "dom_price", "dom_month",
        "dom_basis", "dom_basis_rate", "near_basis", "near_basis_rate",
    ]
    df = df[[c for c in keep if c in df.columns]].copy()
    df["publish_date"] = df["date"].map(_next_day)
    return df


def ensure_spot_complex(
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    fund_dir: Path | None = None,
    force: bool = False,
    on_error: list[str] | None = None,
) -> pd.DataFrame | None:
    """增量更新现货/基差表；失败时回退缓存。"""
    cur = read_cache("spot_complex", fund_dir)
    today = date.today()
    want_start = today - timedelta(days=lookback_days)
    ranges: list[tuple[date, date]] = []

    if force or cur is None:
        ranges.append((want_start, today))
    else:
        mn = min(cur["date"])
        mx = max(cur["date"])
        if (mn - want_start).days > 7:
            ranges.append((want_start, mn - timedelta(days=1)))
        if (today - mx).days >= 1:
            ranges.append((mx - timedelta(days=3), today))

    frames: list[pd.DataFrame] = []
    if cur is not None and not force:
        frames.append(cur)

    for s, e in ranges:
        if s > e:
            continue
        try:
            part = fetch_spot_complex(s, e)
            if not part.empty:
                frames.append(part)
        except Exception as exc:  # 网络/接口异常：记录并回退缓存
            if on_error is not None:
                on_error.append(f"spot_complex {s}~{e}: {type(exc).__name__}: {exc}")

    if not frames:
        return cur
    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(subset=["date", "symbol"], keep="last")
    _write("spot_complex", out, fund_dir, subset=["date", "symbol"])
    return out


# ---------------------------------------------------------------------------
# 抓取：其他日频/周频序列
# ---------------------------------------------------------------------------
def _normalize_date_value(df: pd.DataFrame, value_col: str = "value",
                          value_name: str = "value") -> pd.DataFrame:
    """把 日期/date + 价格/value 结构统一为 date, value。"""
    d = df.copy()
    d.columns = [str(c).strip() for c in d.columns]
    ren = {}
    for c in d.columns:
        lc = c.lower()
        if c in ("日期", "date") or lc == "date":
            ren[c] = "date"
        elif c in ("价格", "value", "数值") or lc in ("value", "price"):
            ren[c] = "value"
    d = d.rename(columns=ren)
    if "value" not in d.columns:
        d = d.rename(columns={value_col: "value"})
    if "date" not in d.columns:
        d["date"] = pd.NaT
    d["date"] = pd.to_datetime(d["date"], errors="coerce").dt.date
    d["value"] = pd.to_numeric(d["value"], errors="coerce")
    d = d.dropna(subset=["date"]).drop_duplicates(subset=["date"], keep="last")
    d["value"] = d["value"].where(d["value"] != 0, np.nan)
    d["publish_date"] = d["date"].map(_next_day)
    return d[["date", "value", "publish_date"]]


def ensure_inventory(fund_dir: Path | None = None, on_error: list[str] | None = None) -> pd.DataFrame | None:
    """豆粕期货库存/仓单（交易所口径，约近 3 个月）。"""
    cur = read_cache("inventory_M", fund_dir)
    try:
        import akshare as ak

        raw = ak.futures_inventory_em(symbol="豆粕")
        if raw is None or raw.empty:
            return cur
        df = raw.rename(columns={"日期": "date", "库存": "inventory", "增减": "change"}).copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
        df["inventory"] = pd.to_numeric(df["inventory"], errors="coerce")
        df["change"] = pd.to_numeric(df["change"], errors="coerce")
        df = df.dropna(subset=["date"]).drop_duplicates(subset=["date"], keep="last")
        df["publish_date"] = df["date"].map(_next_day)
        if cur is not None:
            df = pd.concat([cur, df], ignore_index=True)
            df = df.drop_duplicates(subset=["date"], keep="last")
        _write("inventory_M", df, fund_dir)
        return df
    except Exception as exc:
        if on_error is not None:
            on_error.append(f"inventory_M: {type(exc).__name__}: {exc}")
        return cur


_SERIES_FETCHERS: dict[str, Callable[[], pd.DataFrame]] = {}


def _register(name: str, fn: Callable[[], pd.DataFrame]) -> None:
    _SERIES_FETCHERS[name] = fn


def _make_fetcher(module_attr: str) -> Callable[[], pd.DataFrame]:
    def _f() -> pd.DataFrame:
        import akshare as ak

        raw = getattr(ak, module_attr)()
        return _normalize_date_value(raw)

    return _f


_register("hog_price", _make_fetcher("futures_hog_core"))          # 生猪均价 元/kg
_register("hog_cost", _make_fetcher("futures_hog_cost"))           # 生猪养殖成本 元/头
_register("hog_supply", _make_fetcher("futures_hog_supply"))       # 生猪供给类指标（口径待确认）
_register("feed_price", _make_fetcher("spot_mixed_feed_soozhu"))   # 育肥猪配合料 元/kg
_register("soybean_price", _make_fetcher("spot_soybean_price_soozhu"))  # 大豆现货（源口径）
_register("corn_price", _make_fetcher("spot_corn_price_soozhu"))   # 玉米现货 元/kg


def ensure_series(name: str, fund_dir: Path | None = None,
                  on_error: list[str] | None = None) -> pd.DataFrame | None:
    """抓取并缓存单条 date/value 序列；失败回退缓存。"""
    cur = read_cache(f"{name}", fund_dir)
    fetch = _SERIES_FETCHERS.get(name)
    if fetch is None:
        return cur
    try:
        new = fetch()
        if new is not None and not new.empty:
            if cur is not None:
                new = pd.concat([cur, new], ignore_index=True)
                new = new.drop_duplicates(subset=["date"], keep="last")
            _write(name, new, fund_dir)
            return new
    except Exception as exc:
        if on_error is not None:
            on_error.append(f"{name}: {type(exc).__name__}: {exc}")
    return cur


def ensure_hog_index_weekly(fund_dir: Path | None = None,
                            on_error: list[str] | None = None) -> pd.DataFrame | None:
    """生猪现货价格指数（周频，2015 年起），含成交均价/成交均重。"""
    cur = read_cache("hog_index_weekly", fund_dir)
    try:
        import akshare as ak

        raw = ak.index_hog_spot_price()
        if raw is None or raw.empty:
            return cur
        df = raw.rename(
            columns={"日期": "date", "指数": "index", "成交均价": "price",
                     "成交均重": "weight", "4个月均线": "ma4", "6个月均线": "ma6",
                     "12个月均线": "ma12", "预售均价": "presale_price"}
        ).copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
        df = df.dropna(subset=["date"]).drop_duplicates(subset=["date"], keep="last")
        for c in ("index", "price", "weight", "ma4", "ma6", "ma12", "presale_price"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        # 周频：保守按统计日 + 7 天发布
        df["publish_date"] = df["date"].map(lambda d: _next_day(d, 7))
        if cur is not None:
            df = pd.concat([cur, df], ignore_index=True).drop_duplicates(subset=["date"], keep="last")
        _write("hog_index_weekly", df, fund_dir)
        return df
    except Exception as exc:
        if on_error is not None:
            on_error.append(f"hog_index_weekly: {type(exc).__name__}: {exc}")
        return cur


# ---------------------------------------------------------------------------
# 因子计算
# ---------------------------------------------------------------------------
def pct_rank(series: pd.Series, value: float | None = None) -> float | None:
    """value 在 series 中的历史分位（0~100）。样本不足 10 个返回 None。"""
    s = pd.to_numeric(series, errors="coerce").dropna()
    if value is None or len(s) < 10 or pd.isna(value):
        return None
    return float((s <= value).mean() * 100.0)


def zscore(series: pd.Series, value: float | None = None, window: int = 60) -> float | None:
    s = pd.to_numeric(series, errors="coerce").dropna().tail(window)
    if value is None or len(s) < 20 or pd.isna(value):
        return None
    sd = float(s.std())
    if sd <= 0:
        return None
    return float((value - float(s.mean())) / sd)


def _latest(df: pd.DataFrame | None, col: str, as_of: date | None = None) -> tuple[Any, Any]:
    """返回 (最新值, 最新日期)，可限定 as_of（不使用晚于 as_of 的数据）。"""
    if df is None or df.empty or col not in df.columns:
        return None, None
    d = df.dropna(subset=[col])
    if as_of is not None:
        d = d[pd.to_datetime(d["date"]).dt.date <= as_of]
    if d.empty:
        return None, None
    d = d.sort_values("date")
    row = d.iloc[-1]
    val = row[col]
    if isinstance(val, (np.generic,)):
        val = val.item()
    return (None if pd.isna(val) else float(val)), row["date"]


def _value_change(series: pd.Series, n: int) -> float | None:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) <= n:
        return None
    return float(s.iloc[-1] - s.iloc[-1 - n])


def _pct_change(series: pd.Series, n: int) -> float | None:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) <= n or s.iloc[-1 - n] == 0:
        return None
    return float((s.iloc[-1] / s.iloc[-1 - n] - 1.0) * 100.0)


def _factor(value: float | None, unit: str, pct: float | None, z: float | None,
            direction: str, note: str, as_of: date | None = None,
            extra: dict | None = None) -> dict:
    out = {
        "value": None if value is None else round(float(value), 4),
        "unit": unit,
        "pct": None if pct is None else round(float(pct), 1),
        "z": None if z is None else round(float(z), 2),
        "direction": direction,
        "note": note,
        "as_of": str(as_of) if as_of else None,
    }
    if extra:
        out.update(extra)
    return out


def build_snapshot(as_of: date | None = None, fund_dir: Path | None = None,
                   fetch: bool = False, lookback_days: int = DEFAULT_LOOKBACK_DAYS,
                   errors: list[str] | None = None) -> dict:
    """构建基本面快照（只读观察，不参与信号）。

    Parameters
    ----------
    as_of : 截止日；None 表示用数据里最新的日期。所有序列严格截断到 as_of。
    fund_dir : 数据目录（测试可注入临时目录）。
    fetch : 是否联网更新（False 时只用缓存，便于离线/测试）。
    """
    errs: list[str] = errors if errors is not None else []
    if fetch:
        ensure_spot_complex(lookback_days=lookback_days, fund_dir=fund_dir, on_error=errs)
        ensure_inventory(fund_dir=fund_dir, on_error=errs)
        for nm in _SERIES_FETCHERS:
            ensure_series(nm, fund_dir=fund_dir, on_error=errs)
        ensure_hog_index_weekly(fund_dir=fund_dir, on_error=errs)

    spot = read_cache("spot_complex", fund_dir)
    inv = read_cache("inventory_M", fund_dir)
    hog_price = read_cache("hog_price", fund_dir)
    hog_cost = read_cache("hog_cost", fund_dir)
    hog_supply = read_cache("hog_supply", fund_dir)
    feed = read_cache("feed_price", fund_dir)
    soybean = read_cache("soybean_price", fund_dir)
    corn = read_cache("corn_price", fund_dir)
    hog_weekly = read_cache("hog_index_weekly", fund_dir)

    if as_of is None:
        candidates = []
        for df in (spot, inv, hog_price, feed):
            if df is not None and not df.empty:
                candidates.append(max(df["date"]))
        as_of = max(candidates) if candidates else date.today()

    def spot_series(sym: str, col: str = "spot_price") -> pd.Series:
        if spot is None or spot.empty:
            return pd.Series(dtype=float)
        d = spot[(spot["symbol"] == sym) & (pd.to_datetime(spot["date"]).dt.date <= as_of)]
        d = d.dropna(subset=[col]).sort_values("date")
        return pd.Series(d[col].to_numpy(dtype=float))

    def spot_row(sym: str) -> pd.Series | None:
        if spot is None or spot.empty:
            return None
        d = spot[(spot["symbol"] == sym) & (pd.to_datetime(spot["date"]).dt.date <= as_of)]
        if d.empty:
            return None
        return d.sort_values("date").iloc[-1]

    factors: dict[str, dict] = {}
    m_row = spot_row("M")
    rm_row = spot_row("RM")
    y_row = spot_row("Y")
    c_row = spot_row("C")
    a_row = spot_row("A")

    # F32/F33 基差率与基差动量
    if m_row is not None:
        basis_rate = float(m_row["dom_basis_rate"]) if pd.notna(m_row.get("dom_basis_rate")) else None
        basis_hist = pd.to_numeric(
            spot[(spot["symbol"] == "M") & (pd.to_datetime(spot["date"]).dt.date <= as_of)]["dom_basis_rate"],
            errors="coerce",
        ).dropna()
        basis_pct = pct_rank(basis_hist, basis_rate)
        # 20 个交易日前的基差率
        b20 = None
        if len(basis_hist) > 20:
            b20 = float(basis_hist.iloc[-1] - basis_hist.iloc[-21])
        factors["basis"] = _factor(
            float(m_row["dom_basis"]) if pd.notna(m_row.get("dom_basis")) else None,
            "元/吨", basis_pct,
            zscore(basis_hist, basis_rate, 60),
            "基差走强→现货偏紧→偏多；极低基差（期货升水）→偏空",
            f"现货 {float(m_row['spot_price']):.0f} vs 主力 {float(m_row['dom_price']):.0f}，基差率 {basis_rate*100:.2f}%",
            as_of=m_row["date"],
            extra={"basis_rate_pct": round(basis_rate * 100, 2) if basis_rate is not None else None,
                   "basis_chg_20d": round(b20, 2) if b20 is not None else None},
        )

    # F11 交易所库存/仓单
    if inv is not None and not inv.empty:
        val, d = _latest(inv, "inventory", as_of)
        hist = pd.to_numeric(inv["inventory"], errors="coerce").dropna()
        factors["inventory"] = _factor(
            val, "手/吨（源口径）", pct_rank(hist, val), zscore(hist, val, 60),
            "库存高→供给宽松→偏空；极低库存→挤仓风险",
            f"较上一日 {float(inv.sort_values('date').iloc[-1]['change']):+.0f}；交易所口径，非油厂商业库存",
            as_of=d,
            extra={"chg_1d": float(inv.sort_values("date").iloc[-1]["change"])
                   if pd.notna(inv.sort_values("date").iloc[-1].get("change")) else None,
                   "chg_20d": _value_change(hist, 20)},
        )

    # F35 油粕比（现货）
    if m_row is not None and y_row is not None and float(m_row["spot_price"]) > 0:
        ratio = float(y_row["spot_price"]) / float(m_row["spot_price"])
        m_hist = spot_series("M")
        y_hist = spot_series("Y")
        n = min(len(m_hist), len(y_hist))
        ratio_hist = pd.Series((y_hist.tail(n).to_numpy() / m_hist.tail(n).to_numpy()))
        factors["oil_meal_ratio"] = _factor(
            ratio, "倍", pct_rank(ratio_hist, ratio), zscore(ratio_hist, ratio, 60),
            "油强粕弱→压榨利润由油支撑→粕供给增→偏空；极值有均值回归",
            f"豆油 {float(y_row['spot_price']):.0f} / 豆粕 {float(m_row['spot_price']):.0f}",
            as_of=y_row["date"],
        )

    # F36 豆粕-菜粕价差
    if m_row is not None and rm_row is not None:
        spread = float(m_row["spot_price"]) - float(rm_row["spot_price"])
        m_hist = spot_series("M")
        rm_hist = spot_series("RM")
        n = min(len(m_hist), len(rm_hist))
        spread_hist = pd.Series(m_hist.tail(n).to_numpy() - rm_hist.tail(n).to_numpy())
        factors["meal_rm_spread"] = _factor(
            spread, "元/吨", pct_rank(spread_hist, spread), zscore(spread_hist, spread, 60),
            "豆粕相对菜粕便宜→替代需求增→偏多；价差过高→替代减弱→偏空",
            f"豆粕 {float(m_row['spot_price']):.0f} − 菜粕 {float(rm_row['spot_price']):.0f}",
            as_of=m_row["date"],
        )

    # F37 豆粕/玉米比价
    if m_row is not None and c_row is not None and float(c_row["spot_price"]) > 0:
        ratio = float(m_row["spot_price"]) / float(c_row["spot_price"])
        m_hist = spot_series("M")
        c_hist = spot_series("C")
        n = min(len(m_hist), len(c_hist))
        ratio_hist = pd.Series(m_hist.tail(n).to_numpy() / c_hist.tail(n).to_numpy())
        factors["meal_corn_ratio"] = _factor(
            ratio, "倍", pct_rank(ratio_hist, ratio), zscore(ratio_hist, ratio, 60),
            "比价高→饲料配方减少豆粕→偏空；比价低→增加豆粕→偏多",
            f"豆粕 {float(m_row['spot_price']):.0f} / 玉米 {float(c_row['spot_price']):.0f}",
            as_of=m_row["date"],
        )

    # F2（收入端）压榨综合价值：豆油×0.185 + 豆粕×0.785（元/吨大豆）
    if m_row is not None and y_row is not None:
        crush_rev = float(y_row["spot_price"]) * 0.185 + float(m_row["spot_price"]) * 0.785
        m_hist = spot_series("M")
        y_hist = spot_series("Y")
        n = min(len(m_hist), len(y_hist))
        rev_hist = pd.Series(y_hist.tail(n).to_numpy() * 0.185 + m_hist.tail(n).to_numpy() * 0.785)
        factors["crush_revenue"] = _factor(
            crush_rev, "元/吨大豆", pct_rank(rev_hist, crush_rev), zscore(rev_hist, crush_rev, 60),
            "收入端高→油厂开机意愿强→粕供给增（偏空）；需结合大豆成本看真实利润",
            "Y×0.185 + M×0.785；未扣大豆成本与加工费，仅作压榨收入端代理",
            as_of=m_row["date"],
        )

    # F12/F13 生猪价格、养殖成本、养殖利润
    hp_val, hp_date = _latest(hog_price, "value", as_of)
    hc_val, hc_date = _latest(hog_cost, "value", as_of)
    if hp_val is not None:
        hist = pd.to_numeric(hog_price["value"], errors="coerce").dropna()
        factors["hog_price"] = _factor(
            hp_val, "元/kg", pct_rank(hist, hp_val), zscore(hist, hp_val, 60),
            "猪价高→养殖利润好→补栏/压栏→饲料需求增→偏多（1~2 月滞后）",
            "生猪均价（akshare futures_hog_core）", as_of=hp_date,
        )
    if hc_val is not None:
        factors["hog_cost"] = _factor(
            hc_val, "元/头", pct_rank(pd.to_numeric(hog_cost["value"], errors="coerce").dropna(), hc_val),
            None, "成本高→养殖利润压缩→补栏意愿下降→中期偏空",
            "生猪养殖成本（akshare futures_hog_cost）", as_of=hc_date,
        )
    if hp_val is not None and hc_val is not None:
        profit = hp_val * HOG_WEIGHT_KG - hc_val
        hp_hist = pd.to_numeric(hog_price["value"], errors="coerce").dropna()
        hc_hist = pd.to_numeric(hog_cost["value"], errors="coerce").dropna()
        n = min(len(hp_hist), len(hc_hist))
        profit_hist = pd.Series(hp_hist.tail(n).to_numpy() * HOG_WEIGHT_KG - hc_hist.tail(n).to_numpy())
        factors["hog_profit"] = _factor(
            profit, "元/头", pct_rank(profit_hist, profit), zscore(profit_hist, profit, 60),
            "养殖利润高→补栏→中期饲料需求增→偏多；深度亏损→产能去化→远月偏多但近月需求弱",
            f"猪价 {hp_val:.2f}×{HOG_WEIGHT_KG:.0f}kg − 成本 {hc_val:.0f}（估算口径）",
            as_of=max(hp_date, hc_date),
        )

    # F14 生猪供给类指标（口径待确认，仅展示）
    hs_val, hs_date = _latest(hog_supply, "value", as_of)
    if hs_val is not None:
        factors["hog_supply"] = _factor(
            hs_val, "源口径", pct_rank(pd.to_numeric(hog_supply["value"], errors="coerce").dropna(), hs_val),
            None, "供给指标高位→中期生猪供给增→饲料需求增（滞后）；口径待确认",
            "akshare futures_hog_supply，序列较短且疑似停更", as_of=hs_date,
        )

    # 周频生猪指数（更长历史，用于交叉验证）
    if hog_weekly is not None and not hog_weekly.empty and "price" in hog_weekly.columns:
        w_val, w_date = _latest(hog_weekly, "price", as_of)
        if w_val is not None:
            factors["hog_price_weekly"] = _factor(
                w_val, "元/kg", None, None,
                "周频现货指数，用于与日频猪价交叉验证",
                "akshare index_hog_spot_price 成交均价", as_of=w_date,
            )

    # 饲料/大豆/玉米现货（序列短，仅展示最新值）
    for name, df, unit, note in (
        ("feed_price", feed, "元/kg", "育肥猪配合料价格；序列仅约 2 周，作饲料成本代理"),
        ("soybean_price", soybean, "元/kg（源口径待核）", "大豆现货；用于观察进口/国产大豆成本变化"),
        ("corn_price", corn, "元/kg", "玉米现货；用于豆粕/玉米比价与饲料成本"),
    ):
        v, d = _latest(df, "value", as_of)
        if v is not None:
            hist = pd.to_numeric(df["value"], errors="coerce").dropna()
            factors[name] = _factor(
                v, unit, pct_rank(hist, v), None, "成本/替代观察项", note,
                as_of=d, extra={"chg_pct_5d": _pct_change(hist, 5)},
            )

    # ---- 综合评分（仅观察；未经验证，不进入信号）----
    # 每个因子：方向为正表示“分位越高越偏多”；为负反之。权重合计归一化。
    score_map = {
        "basis": (0.22, +1),          # 基差高→现货强→偏多
        "inventory": (0.20, -1),      # 库存高→偏空
        "oil_meal_ratio": (0.15, -1), # 油强粕弱→粕供给增→偏空
        "meal_rm_spread": (0.15, -1), # 豆粕相对菜粕贵→替代减弱→偏空
        "meal_corn_ratio": (0.10, -1),# 比价高→配方减豆粕→偏空
        "hog_profit": (0.18, +1),     # 养殖利润高→补栏→中期偏多
    }
    num = 0.0
    den = 0.0
    for key, (w, sign) in score_map.items():
        f = factors.get(key)
        if not f or f.get("pct") is None:
            continue
        s = (float(f["pct"]) - 50.0) / 50.0  # -1 ~ +1
        num += w * sign * s
        den += w
    composite = round(num / den, 3) if den > 0 else None
    if composite is None:
        stance = "数据不足"
    elif composite >= 0.3:
        stance = "偏多"
    elif composite <= -0.3:
        stance = "偏空"
    else:
        stance = "中性"

    # ---- 风险提示 ----
    risks: list[str] = []
    def _pct(key: str) -> float | None:
        f = factors.get(key) or {}
        return f.get("pct")

    b = _pct("basis")
    if b is not None and b <= 10:
        risks.append("基差处于历史低位（期货大幅升水），做多需防期现回归压力")
    if b is not None and b >= 90:
        risks.append("基差处于历史高位（现货紧张），做空需防挤仓/近月逼仓")
    inv_p = _pct("inventory")
    if inv_p is not None and inv_p >= 85:
        risks.append("交易所库存处于历史高位，供给压力偏大")
    if inv_p is not None and inv_p <= 15:
        risks.append("交易所库存处于历史低位，注意近月挤仓风险")
    hp_profit = _pct("hog_profit")
    if hp_profit is not None and hp_profit <= 10:
        risks.append("生猪养殖深度亏损，中期产能去化或抬升远月，但近月饲料需求偏弱")
    om = _pct("oil_meal_ratio")
    if om is not None and om >= 90:
        risks.append("油粕比处于历史高位（油强粕弱），压榨由豆油支撑，豆粕供给端偏空")
    mr = _pct("meal_rm_spread")
    if mr is not None and mr >= 90:
        risks.append("豆粕-菜粕价差历史高位，饲料替代或压制豆粕需求")
    if not risks:
        risks.append("暂无极端基本面信号（分位均在 10%~90% 区间内）")

    # ---- 数据质量 ----
    quality: list[dict] = []
    for nm, df, label in (
        ("spot_complex", spot, "现货/基差（M/RM/Y/C/A）"),
        ("inventory_M", inv, "交易所库存/仓单"),
        ("hog_price", hog_price, "生猪均价"),
        ("hog_cost", hog_cost, "生猪养殖成本"),
        ("hog_supply", hog_supply, "生猪供给（口径待确认）"),
        ("feed_price", feed, "育肥猪配合料价格"),
        ("soybean_price", soybean, "大豆现货"),
        ("corn_price", corn, "玉米现货"),
        ("hog_index_weekly", hog_weekly, "生猪现货指数（周频）"),
    ):
        if df is None or df.empty:
            quality.append({"dataset": label, "status": "missing", "latest": None, "rows": 0})
            continue
        latest = max(pd.to_datetime(df["date"]).dt.date)
        stale = (as_of - latest).days
        quality.append({
            "dataset": label,
            "status": "ok" if stale <= 7 else "stale",
            "latest": str(latest),
            "rows": int(len(df)),
            "stale_days": int(stale),
        })

    snapshot = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "as_of": str(as_of),
        "mode": "P0-observation-only",
        "disclaimer": "基本面仪表盘仅用于观察与风险提示，不改变系统的四类交易信号；"
                      "所有因子未经验证，不构成投资建议。",
        "composite": {"score": composite, "stance": stance,
                      "weights": {k: v[0] for k, v in score_map.items()},
                      "note": "评分基于各因子历史分位与方向假设，未经 walk-forward 验证"},
        "factors": factors,
        "risk_flags": risks,
        "data_quality": quality,
        "errors": errs,
        "units_note": {
            "hog_profit": f"猪价×{HOG_WEIGHT_KG:.0f}kg − 养殖成本；体重为固定假设",
            "crush_revenue": "豆油×0.185 + 豆粕×0.785，未扣大豆成本与加工费",
            "inventory": "交易所库存/仓单口径，不等于油厂商业库存",
        },
    }
    return snapshot


# ---------------------------------------------------------------------------
# 输出：JSON + Markdown
# ---------------------------------------------------------------------------
def write_snapshot(snapshot: dict, out_dir: Path | None = None) -> Path:
    d = Path(out_dir) if out_dir is not None else OUT_TUNING
    d.mkdir(parents=True, exist_ok=True)
    p = d / "fundamentals_snapshot.json"
    p.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def render_markdown(snapshot: dict) -> str:
    as_of = snapshot.get("as_of", "")
    comp = snapshot.get("composite", {})
    score = comp.get("score")
    stance = comp.get("stance", "")
    lines = [
        f"# 豆粕基本面仪表盘（P0 观察层）— {as_of}",
        "",
        f"> 生成时间：{snapshot.get('generated_at', '')}　|　数据截止：{as_of}　|　"
        f"模式：**只观察，不改变四类信号**",
        "",
        "## 一、综合基本面评分",
        "",
        f"- **评分：{score if score is not None else 'N/A'}（{stance}）**",
        "- 评分 = Σ(权重 × 方向 × 分位标准化)，范围 −1~+1；基于未经验证的方向假设，仅供观察。",
        "",
        "## 二、核心读数",
        "",
        "| 因子 | 最新值 | 单位 | 历史分位 | 方向含义 | 截止日 |",
        "| --- | ---: | --- | ---: | --- | --- |",
    ]
    order = [
        ("basis", "豆粕基差（主力）"),
        ("inventory", "交易所豆粕库存/仓单"),
        ("crush_revenue", "盘面压榨综合价值（收入端）"),
        ("oil_meal_ratio", "油粕比"),
        ("meal_rm_spread", "豆粕-菜粕价差"),
        ("meal_corn_ratio", "豆粕/玉米比价"),
        ("hog_price", "生猪均价"),
        ("hog_cost", "生猪养殖成本"),
        ("hog_profit", "生猪养殖利润（估算）"),
        ("hog_supply", "生猪供给指标"),
        ("feed_price", "育肥猪配合料价格"),
        ("soybean_price", "大豆现货"),
        ("corn_price", "玉米现货"),
    ]
    for key, label in order:
        f = (snapshot.get("factors") or {}).get(key)
        if not f:
            continue
        val = f.get("value")
        val_s = "N/A" if val is None else f"{val:,.2f}"
        pct = f.get("pct")
        pct_s = "N/A" if pct is None else f"{pct:.0f}%"
        lines.append(
            f"| {label} | {val_s} | {f.get('unit', '')} | {pct_s} | {f.get('direction', '')} | {f.get('as_of', '')} |"
        )

    extra_keys = [k for k in (snapshot.get("factors") or {}) if k not in dict(order)]
    if extra_keys:
        lines += ["", "## 三、其他读数", "",
                  "| 因子 | 最新值 | 单位 | 历史分位 | 说明 |", "| --- | ---: | --- | ---: | --- |"]
        for k in extra_keys:
            f = snapshot["factors"][k]
            val = f.get("value")
            val_s = "N/A" if val is None else f"{val:,.2f}"
            pct = f.get("pct")
            pct_s = "N/A" if pct is None else f"{pct:.0f}%"
            lines.append(f"| {k} | {val_s} | {f.get('unit', '')} | {pct_s} | {f.get('note', '')} |")

    lines += ["", "## 四、风险提示", ""]
    for r in snapshot.get("risk_flags", []):
        lines.append(f"- {r}")

    lines += ["", "## 五、数据质量", "",
              "| 数据集 | 状态 | 最新日期 | 行数 | 距截止日 |",
              "| --- | --- | --- | ---: | ---: |"]
    for q in snapshot.get("data_quality", []):
        stale = q.get("stale_days")
        lines.append(
            f"| {q.get('dataset')} | {q.get('status')} | {q.get('latest') or 'N/A'} | {q.get('rows', 0)} | "
            f"{'N/A' if stale is None else str(stale) + ' 天'} |"
        )

    lines += [
        "",
        "## 六、口径与防未来函数说明",
        "",
        "- 每行数据含 `date`（统计期）与 `publish_date`（实际可得日）；日频 +1 天、周频 +7 天、月频 +35 天。",
        "- 当前快照只做 EOD 展示；若后续接入信号/ML 特征，必须按 `publish_date` 对齐到下一交易日。",
        "- 交易所库存 ≠ 油厂商业库存；养殖利润为固定体重估算；压榨利润仅为收入端代理。",
        "- 本文件由 `src/sm/fundamentals.py` 生成，不改变 `output/signals/latest.json` 的四类信号。",
    ]

    if snapshot.get("errors"):
        lines += ["", "## 七、抓取告警", ""]
        for e in snapshot["errors"]:
            lines.append(f"- `{e}`")
    return "\n".join(lines) + "\n"


def write_markdown(snapshot: dict, out_dir: Path | None = None) -> Path:
    d = Path(out_dir) if out_dir is not None else OUT_REPORTS
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"豆粕基本面仪表盘_{snapshot.get('as_of', 'unknown')}.md"
    p.write_text(render_markdown(snapshot), encoding="utf-8")
    return p
