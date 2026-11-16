"""回测基础设施：数据加载、技术指标、逐日事件回测、绩效指标。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
FUT = BASE.parent / "futures_margin"
Fees = FUT / "fees.csv"
Hist = FUT / "hist_cont"

# 品种 -> 宏观过滤候选（按板块）
FAMILY_FILTERS = {
    "黑色": ["pmi", "ppi"],
    "有色": ["pmi", "ppi"],
    "能化": ["ppi", "pmi"],
    "农产品": ["cpi", "ppi"],
    "金融": ["pmi", "m2"],
    "集运": ["pmi", "ppi"],
}
FAMILY_OF = {
    "rb": "黑色", "hc": "黑色", "i": "黑色", "j": "黑色", "jm": "黑色", "sf": "黑色",
    "sm": "黑色", "ss": "黑色", "wr": "黑色",
    "cu": "有色", "al": "有色", "zn": "有色", "pb": "有色", "ni": "有色", "sn": "有色",
    "au": "有色", "ag": "有色", "bc": "有色", "ao": "有色", "si": "有色", "lc": "有色",
    "ps": "有色", "pt": "有色", "pd": "有色", "ad": "有色",
    "sc": "能化", "lu": "能化", "fu": "能化", "bu": "能化", "ru": "能化", "nr": "能化",
    "sp": "能化", "TA": "能化", "MA": "能化", "eg": "能化", "eb": "能化", "pp": "能化",
    "l": "能化", "v": "能化", "pg": "能化", "br": "能化", "PX": "能化", "PR": "能化",
    "PL": "能化", "SH": "能化", "UR": "能化", "FG": "能化", "SA": "能化", "bz": "能化",
    "op": "能化",
    "a": "农产品", "b": "农产品", "m": "农产品", "y": "农产品", "p": "农产品",
    "c": "农产品", "cs": "农产品", "jd": "农产品", "lh": "农产品", "rr": "农产品",
    "OI": "农产品", "RM": "农产品", "SR": "农产品", "CF": "农产品", "CY": "农产品",
    "AP": "农产品", "CJ": "农产品", "PK": "农产品", "RS": "农产品", "JR": "农产品",
    "RI": "农产品", "WH": "农产品", "PM": "农产品", "lg": "农产品", "fb": "农产品",
    "bb": "农产品",
    "IF": "金融", "IH": "金融", "IC": "金融", "IM": "金融",
    "T": "金融", "TF": "金融", "TS": "金融", "TL": "金融",
    "ec": "集运",
}

# 模板中文名/类型
TEMPLATE_META = {
    "ema": ("双均线趋势", "趋势"),
    "don": ("唐奇安通道突破", "趋势"),
    "roc": ("动量强弱", "趋势"),
    "rsi": ("RSI 超买超卖反转", "反转"),
    "boll": ("布林带均值回归", "反转"),
    "don_adx": ("ADX 趋势突破", "趋势"),
    "pullback": ("趋势回调入场", "趋势"),
}


def load_products(capital: float = 10000.0) -> pd.DataFrame:
    fees = pd.read_csv(Fees)
    fees.columns = [c.strip() for c in fees.columns]
    for c in ["合约乘数", "做多保证金率", "最新价", "持仓量", "成交量", "1手市值",
              "最小跳动", "开仓费用/手", "平仓费用/手", "开仓费率", "平仓费率"]:
        fees[c] = pd.to_numeric(fees[c], errors="coerce")
    df = (
        fees.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
    )
    df = df[df["持仓量"] > 0].copy()
    df["保证金"] = (df["最新价"] * df["合约乘数"] * df["做多保证金率"]).round(0)
    df["可交易1万"] = df["保证金"] <= capital
    df["所需本金"] = np.maximum(capital, np.ceil(df["保证金"] * 1.5 / 1000) * 1000)
    df["板块"] = df["品种代码"].map(FAMILY_OF).fillna("农产品")
    return df.reset_index(drop=True)


def load_prices(code: str, max_bars: int = 1600) -> pd.DataFrame | None:
    path = Hist / f"{code.upper()}0.csv"
    if not path.exists():
        return None
    df = pd.read_csv(path)
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[df["close"] > 0].copy()
    if len(df) < 300:
        return None
    df = df.tail(max_bars).reset_index(drop=True)
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float)
    df["volume"] = df["volume"].fillna(0).astype(float)
    return df


# ---------------- 指标 ----------------
def sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if n <= 0 or len(x) < n:
        return out
    c = np.cumsum(np.insert(x, 0, 0.0))
    out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.empty(len(x))
    k = 2.0 / (n + 1)
    prev = x[0]
    for i, v in enumerate(x):
        prev = v if i == 0 else v * k + prev * (1 - k)
        out[i] = prev
    return out


def atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    tr = np.full(len(c), np.nan)
    tr[0] = h[0] - l[0]
    for i in range(1, len(c)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    return sma(tr, n)


def rsi(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    gains = np.zeros(len(c))
    losses = np.zeros(len(c))
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        gains[i] = max(ch, 0)
        losses[i] = max(-ch, 0)
    ag = gains[1:n + 1].mean()
    al = losses[1:n + 1].mean()
    out[n] = 100 - 100 / (1 + ag / (al if al else 1e-9))
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out[i] = 100 - 100 / (1 + ag / (al if al else 1e-9))
    return out


def boll(c: np.ndarray, n: int, k: float):
    mid = sma(c, n)
    sd = np.full(len(c), np.nan)
    for i in range(n - 1, len(c)):
        sd[i] = c[i - n + 1:i + 1].std()
    return mid, mid + k * sd, mid - k * sd


# ---------------- 策略信号 ----------------
def sig_ema(c: np.ndarray, fast: int, slow: int) -> np.ndarray:
    ef, es = ema(c, fast), ema(c, slow)
    s = np.where(ef > es, 1, np.where(ef < es, -1, 0)).astype(int)
    return s


def sig_donchian(c: np.ndarray, h: np.ndarray, l: np.ndarray, entry: int, exit_n: int) -> np.ndarray:
    n = len(c)
    s = np.zeros(n, dtype=int)
    pos = 0
    for i in range(n):
        if i < entry + 1:
            s[i] = pos
            continue
        up = h[i - entry:i].max()
        dn = l[i - entry:i].min()
        if pos == 0:
            if c[i] > up:
                pos = 1
            elif c[i] < dn:
                pos = -1
        elif pos == 1:
            if c[i] < l[i - exit_n:i].min():
                pos = 0
        else:
            if c[i] > h[i - exit_n:i].max():
                pos = 0
        s[i] = pos
    return s


def sig_rsi(c: np.ndarray, n: int, low: float, high: float) -> np.ndarray:
    r = rsi(c, n)
    s = np.zeros(len(c), dtype=int)
    pos = 0
    for i in range(len(c)):
        if np.isnan(r[i]):
            s[i] = pos
            continue
        if pos == 0:
            if r[i] < low:
                pos = 1
            elif r[i] > high:
                pos = -1
        elif pos == 1 and r[i] > 50:
            pos = 0
        elif pos == -1 and r[i] < 50:
            pos = 0
        s[i] = pos
    return s


def sig_boll(c: np.ndarray, n: int, k: float) -> np.ndarray:
    mid, up, dn = boll(c, n, k)
    s = np.zeros(len(c), dtype=int)
    pos = 0
    for i in range(len(c)):
        if np.isnan(up[i]):
            s[i] = pos
            continue
        if pos == 0:
            if c[i] < dn[i]:
                pos = 1
            elif c[i] > up[i]:
                pos = -1
        elif pos == 1 and c[i] > mid[i]:
            pos = 0
        elif pos == -1 and c[i] < mid[i]:
            pos = 0
        s[i] = pos
    return s


def sig_roc(c: np.ndarray, n: int, th: float) -> np.ndarray:
    roc = np.full(len(c), np.nan)
    roc[n:] = c[n:] / c[:-n] - 1
    s = np.zeros(len(c), dtype=int)
    pos = 0
    for i in range(len(c)):
        if np.isnan(roc[i]):
            s[i] = pos
            continue
        if pos == 0:
            if roc[i] > th:
                pos = 1
            elif roc[i] < -th:
                pos = -1
        elif pos == 1 and roc[i] < 0:
            pos = 0
        elif pos == -1 and roc[i] > 0:
            pos = 0
        s[i] = pos
    return s


# ---------------- 回测 ----------------
@dataclass
class Trade:
    direction: int
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    pnl: float
    bars: int
    reason: str = ""


@dataclass
class Result:
    curve: np.ndarray
    trades: list[Trade] = field(default_factory=list)
    capital: float = 10000.0
    skipped: int = 0


def backtest(
    df: pd.DataFrame,
    *,
    mult: float,
    tick: float,
    fee_open_rate: float,
    fee_open_fixed: float,
    fee_close_rate: float,
    fee_close_fixed: float,
    margin_rate: float,
    capital: float,
    sig: np.ndarray,
    stop_mult: float,
    atr_n: int = 14,
) -> Result:
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    dates = df["date"].astype(str).tolist()
    n = len(c)
    a = atr(h, l, c, atr_n)
    slip = 0.5 * tick
    realized = float(capital)
    pos = 0
    entry_px = 0.0
    entry_i = 0
    stop = 0.0
    pending = 0
    blocked = 0
    curve = np.full(n, float(capital))
    trades: list[Trade] = []
    skipped = 0

    for i in range(n):
        # 1) 执行昨日收盘产生的目标仓位（今日开盘成交）
        if i > 0 and pending != pos:
            if pos != 0:
                px = o[i] - pos * slip
                fee = fee_close_rate * px * mult + fee_close_fixed
                pnl = (px - entry_px) * mult * pos - fee
                realized += pnl
                trades.append(Trade(pos, dates[entry_i], entry_px, dates[i], px, pnl, i - entry_i, "signal"))
                pos = 0
            if pending != 0:
                px = o[i] + pending * slip
                need = px * mult * margin_rate
                fee = fee_open_rate * px * mult + fee_open_fixed
                if realized - fee > need * 1.10 and not np.isnan(a[i - 1]):
                    realized -= fee
                    pos = pending
                    entry_px = px
                    entry_i = i
                    stop = px - pos * stop_mult * a[i - 1]
                else:
                    skipped += 1
                    blocked = pending

        # 2) 盘中止损
        if pos != 0:
            hit = (pos > 0 and l[i] <= stop) or (pos < 0 and h[i] >= stop)
            if hit:
                px = stop if (pos > 0 and o[i] >= stop) or (pos < 0 and o[i] <= stop) else o[i]
                fee = fee_close_rate * px * mult + fee_close_fixed
                pnl = (px - entry_px) * mult * pos - fee
                realized += pnl
                trades.append(Trade(pos, dates[entry_i], entry_px, dates[i], px, pnl, i - entry_i, "stop"))
                blocked = pos
                pos = 0

        # 3) 盯市
        eq = realized + (pos * (c[i] - entry_px) * mult if pos else 0.0)
        curve[i] = eq

        # 4) 保证金不足强平
        if pos != 0 and eq < c[i] * mult * margin_rate * 0.85:
            px = c[i]
            fee = fee_close_rate * px * mult + fee_close_fixed
            pnl = (px - entry_px) * mult * pos - fee
            realized += pnl
            trades.append(Trade(pos, dates[entry_i], entry_px, dates[i], px, pnl, i - entry_i, "margin"))
            pos = 0

        # 5) 收盘信号 -> 明日目标
        target = int(sig[i])
        if blocked != 0:
            if target == blocked:
                target = 0
            else:
                blocked = 0
        pending = target

    # 收盘仍持仓：按最后收盘价平仓
    if pos != 0:
        px = c[-1]
        fee = fee_close_rate * px * mult + fee_close_fixed
        pnl = (px - entry_px) * mult * pos - fee
        realized += pnl
        trades.append(Trade(pos, dates[entry_i], entry_px, dates[-1], px, pnl, n - 1 - entry_i, "eod"))
        pos = 0
        curve[-1] = realized

    return Result(curve=curve, trades=trades, capital=capital, skipped=skipped)


def metrics(curve: np.ndarray, trades: list[Trade], capital: float, start: int = 0, dates: list[str] | None = None) -> dict:
    seg = curve[start:]
    end_eq = seg[-1]
    base = curve[start - 1] if start > 0 else capital
    if dates is not None and start > 0:
        start_date = dates[start]
        trades = [t for t in trades if t.entry_date >= start_date]
    ret = end_eq / base - 1 if base else 0.0
    n = len(seg)
    ann = (1 + ret) ** (252 / n) - 1 if n > 0 and ret > -1 else -1.0
    peak = np.maximum.accumulate(seg)
    dd = seg / peak - 1
    mdd = float(dd.min()) if len(dd) else 0.0
    r = np.diff(seg) / np.where(seg[:-1] != 0, seg[:-1], 1)
    sharpe = float(r.mean() / r.std() * np.sqrt(252)) if len(r) > 5 and r.std() > 0 else 0.0
    tr = trades
    wins = [t.pnl for t in tr if t.pnl > 0]
    losses = [t.pnl for t in tr if t.pnl < 0]
    win_rate = len(wins) / len(tr) if tr else 0.0
    pf = sum(wins) / abs(sum(losses)) if losses else (float("inf") if wins else 0.0)
    return {
        "ret": ret,
        "ann": ann,
        "mdd": mdd,
        "sharpe": sharpe,
        "calmar": ann / abs(mdd) if mdd < 0 else 0.0,
        "trades": len(tr),
        "win_rate": win_rate,
        "pf": pf,
        "end_equity": end_eq,
    }


def adx(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    ln = len(c)
    tr = np.zeros(ln)
    plus = np.zeros(ln)
    minus = np.zeros(ln)
    for i in range(1, ln):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        plus[i] = up if (up > dn and up > 0) else 0.0
        minus[i] = dn if (dn > up and dn > 0) else 0.0
    atr_s = np.zeros(ln)
    p_s = np.zeros(ln)
    m_s = np.zeros(ln)
    if ln > n:
        atr_s[n] = tr[1:n + 1].sum()
        p_s[n] = plus[1:n + 1].sum()
        m_s[n] = minus[1:n + 1].sum()
        for i in range(n + 1, ln):
            atr_s[i] = atr_s[i - 1] - atr_s[i - 1] / n + tr[i]
            p_s[i] = p_s[i - 1] - p_s[i - 1] / n + plus[i]
            m_s[i] = m_s[i - 1] - m_s[i - 1] / n + minus[i]
    dx = np.full(ln, np.nan)
    for i in range(n, ln):
        if atr_s[i] <= 0:
            continue
        pdi = 100 * p_s[i] / atr_s[i]
        mdi = 100 * m_s[i] / atr_s[i]
        s = pdi + mdi
        dx[i] = 100 * abs(pdi - mdi) / s if s > 0 else 0.0
    out = np.full(ln, np.nan)
    if ln > 2 * n:
        out[2 * n - 1] = np.nanmean(dx[n:2 * n])
        for i in range(2 * n, ln):
            out[i] = (out[i - 1] * (n - 1) + dx[i]) / n
    return out


def sig_don_adx(c: np.ndarray, h: np.ndarray, l: np.ndarray, entry: int, exit_n: int, adx_min: float) -> np.ndarray:
    n = len(c)
    a = adx(h, l, c, 14)
    s = np.zeros(n, dtype=int)
    pos = 0
    for i in range(n):
        if i < entry + 1 or np.isnan(a[i]):
            s[i] = pos
            continue
        up = h[i - entry:i].max()
        dn = l[i - entry:i].min()
        if pos == 0 and a[i] > adx_min:
            if c[i] > up:
                pos = 1
            elif c[i] < dn:
                pos = -1
        elif pos == 1:
            if c[i] < l[i - exit_n:i].min():
                pos = 0
        elif pos == -1:
            if c[i] > h[i - exit_n:i].max():
                pos = 0
        s[i] = pos
    return s


def sig_pullback(c: np.ndarray, ma_n: int = 60, rsi_n: int = 2,
                 buy_th: float = 10, sell_th: float = 90, exit_rsi: float = 65) -> np.ndarray:
    ma = sma(c, ma_n)
    r = rsi(c, rsi_n)
    n = len(c)
    s = np.zeros(n, dtype=int)
    pos = 0
    for i in range(n):
        if np.isnan(ma[i]) or np.isnan(r[i]):
            s[i] = pos
            continue
        if pos == 0:
            if c[i] > ma[i] and r[i] < buy_th:
                pos = 1
            elif c[i] < ma[i] and r[i] > sell_th:
                pos = -1
        elif pos == 1:
            if r[i] > exit_rsi or c[i] < ma[i]:
                pos = 0
        elif pos == -1:
            if r[i] < 100 - exit_rsi or c[i] > ma[i]:
                pos = 0
        s[i] = pos
    return s


def apply_macro_filter(sig: np.ndarray, mode: str, allow_long: np.ndarray, allow_short: np.ndarray) -> np.ndarray:
    if mode == "none":
        return sig
    out = sig.copy()
    out[(out > 0) & (~allow_long)] = 0
    out[(out < 0) & (~allow_short)] = 0
    return out


def macro_series(macro: pd.DataFrame, dates: list[str]) -> dict[str, np.ndarray]:
    """把月度宏观值（滞后一个月，避免未来函数）映射到交易日。"""
    m = macro.copy()
    m["date"] = pd.to_datetime(m["date"])
    m = m.sort_values("date").reset_index(drop=True)
    # 滞后一个月：下个月初使用上个月的数值
    m["eff"] = m["date"] + pd.offsets.MonthBegin(1)
    daily = pd.DataFrame({"date": pd.to_datetime(dates)})
    out = {}
    for col in ["pmi", "cpi_yoy", "ppi_yoy", "m2_yoy"]:
        tmp = m[["eff", col]].dropna().rename(columns={"eff": "date"})
        merged = pd.merge_asof(daily.sort_values("date"), tmp.sort_values("date"), on="date", direction="backward")
        out[col] = merged[col].to_numpy(float)
    return out


def macro_flags(macro_daily: dict[str, np.ndarray], mode: str, family: str) -> tuple[np.ndarray, np.ndarray]:
    n = len(next(iter(macro_daily.values())))
    ones = np.ones(n, dtype=bool)
    zeros = np.zeros(n, dtype=bool)
    if mode == "none":
        return ones, ones
    x = macro_daily.get({"pmi": "pmi", "ppi": "ppi_yoy", "cpi": "cpi_yoy", "m2": "m2_yoy"}[mode])
    if x is None:
        return ones, ones
    long_ok = np.where(np.isnan(x), True, x >= (50 if mode == "pmi" else 0))
    short_ok = np.where(np.isnan(x), True, x < (50 if mode == "pmi" else 0))
    return long_ok, short_ok
