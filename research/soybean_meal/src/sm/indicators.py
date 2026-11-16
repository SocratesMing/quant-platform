"""技术指标库。

所有指标都只使用「当前 bar 及之前」的数据：滚动窗口一律以当根为右端点，
需要前 n 根确认的指标会自然产生 NaN 前缀。模型里使用 NaN 判断数据是否就绪，
**不要**用 shift(-1) / 中心化窗口等未来数据。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _s(x) -> pd.Series:
    return pd.Series(np.asarray(x, dtype="float64"))


def safe_div(a: np.ndarray, b: np.ndarray, fill: float = 0.0) -> np.ndarray:
    a = np.asarray(a, dtype="float64")
    b = np.asarray(b, dtype="float64")
    out = np.full(len(a), fill, dtype="float64")
    np.divide(a, b, out=out, where=np.abs(b) > 1e-12)
    return out


# ---------------------------------------------------------------- 均线类
def sma(x, n: int) -> np.ndarray:
    """简单移动平均。"""
    return _s(x).rolling(n, min_periods=n).mean().to_numpy()


def ema(x, n: int) -> np.ndarray:
    """指数移动平均（adjust=False，与交易软件一致）。"""
    return _s(x).ewm(span=n, adjust=False, min_periods=1).mean().to_numpy()


def wilder(x, n: int) -> np.ndarray:
    """Wilder 平滑（RMA），用于 ATR / RSI / ADX。"""
    return _s(x).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().to_numpy()


# ---------------------------------------------------------------- 波动类
def true_range(high, low, close) -> np.ndarray:
    h, l, c = _s(high), _s(low), _s(close)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    tr.iloc[0] = (h.iloc[0] - l.iloc[0])
    return tr.to_numpy()


def atr(high, low, close, n: int = 14) -> np.ndarray:
    """平均真实波幅 ATR（Wilder）。"""
    return wilder(true_range(high, low, close), n)


def atr_pct(high, low, close, n: int = 14) -> np.ndarray:
    """ATR / 收盘价，跨品种可比的波动率。"""
    return safe_div(atr(high, low, close, n), np.asarray(close, dtype="float64"))


# ---------------------------------------------------------------- 趋势类
def adx(high, low, close, n: int = 14) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Wilder ADX，返回 (adx, +DI, -DI)。"""
    h, l, c = _s(high), _s(low), _s(close)
    tr = true_range(h, l, c)
    up = h.diff()
    dn = -l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr_n = wilder(tr, n)
    plus_sm = wilder(plus_dm, n)
    minus_sm = wilder(minus_dm, n)
    pdi = 100.0 * safe_div(plus_sm, atr_n)
    mdi = 100.0 * safe_div(minus_sm, atr_n)
    dx = 100.0 * safe_div(np.abs(pdi - mdi), pdi + mdi)
    adx_n = wilder(dx, n)
    return adx_n, pdi, mdi


def macd(close, fast: int = 12, slow: int = 26, signal: int = 9):
    """MACD，返回 (DIF, DEA, HIST)，HIST 采用国内软件的 2*(DIF-DEA)。"""
    c = _s(close)
    dif = _s(ema(c, fast)) - _s(ema(c, slow))
    dea = _s(ema(dif, signal))
    hist = 2.0 * (dif - dea)
    return dif.to_numpy(), dea.to_numpy(), hist.to_numpy()


def roc(close, n: int) -> np.ndarray:
    """n 日收益率。"""
    return _s(close).pct_change(n).to_numpy()


def rolling_slope(x, n: int, normalize: bool = True) -> np.ndarray:
    """n 日 OLS 斜率（默认按均价归一化，得到「每日涨跌 %」）。"""
    s = _s(x)

    def _fit(a: np.ndarray) -> float:
        t = np.arange(len(a), dtype="float64")
        var = ((t - t.mean()) ** 2).sum()
        if var <= 0:
            return 0.0
        slope = ((t - t.mean()) * (a - a.mean())).sum() / var
        if normalize and abs(a.mean()) > 1e-12:
            slope = slope / a.mean()
        return slope

    return s.rolling(n, min_periods=n).apply(_fit, raw=True).to_numpy()


def efficiency_ratio(close, n: int) -> np.ndarray:
    """Kaufman 效率系数：|net change| / sum(|daily change|)，0~1。"""
    c = _s(close)
    net = (c - c.shift(n)).abs()
    path = c.diff().abs().rolling(n, min_periods=n).sum()
    return safe_div(net.to_numpy(), path.to_numpy())


# ---------------------------------------------------------------- 反转 / 通道
def rsi(close, n: int = 14) -> np.ndarray:
    """Wilder RSI。"""
    c = _s(close)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = wilder(gain.to_numpy(), n)
    avg_loss = wilder(loss.to_numpy(), n)
    rs = safe_div(avg_gain, avg_loss, fill=0.0)
    out = 100.0 - 100.0 / (1.0 + rs)
    out[np.isnan(avg_gain)] = np.nan
    return out


def boll(close, n: int = 20, k: float = 2.0):
    """布林带，返回 (mid, upper, lower, bandwidth, pct_b)。"""
    c = _s(close)
    mid = sma(c, n)
    sd = c.rolling(n, min_periods=n).std(ddof=0).to_numpy()
    upper = mid + k * sd
    lower = mid - k * sd
    bw = safe_div(upper - lower, mid)
    pct_b = safe_div(c.to_numpy() - lower, upper - lower)
    return mid, upper, lower, bw, pct_b


def donchian(high, low, n: int) -> tuple[np.ndarray, np.ndarray]:
    """唐奇安通道：**前 n 根**（不含当根）的最高价 / 最低价，避免自我包含。"""
    h, l = _s(high), _s(low)
    upper = h.shift(1).rolling(n, min_periods=n).max().to_numpy()
    lower = l.shift(1).rolling(n, min_periods=n).min().to_numpy()
    return upper, lower


def chandelier(high, low, close, n: int = 22, mult: float = 3.0):
    """吊灯止损：返回 (多头止损线, 空头止损线)。

    多头止损 = 最近 n 根最高价 - mult*ATR；空头止损 = 最近 n 根最低价 + mult*ATR。
    """
    h, l = _s(high), _s(low)
    a = atr(h, l, close, 14)
    long_stop = h.rolling(n, min_periods=n).max().to_numpy() - mult * a
    short_stop = l.rolling(n, min_periods=n).min().to_numpy() + mult * a
    return long_stop, short_stop


# ---------------------------------------------------------------- 量能 / 统计类
def obv(close, volume) -> np.ndarray:
    c, v = _s(close), _s(volume)
    sign = np.sign(c.diff().fillna(0.0))
    return (sign * v).cumsum().to_numpy()


def rolling_zscore(x, n: int) -> np.ndarray:
    s = _s(x)
    mean = s.rolling(n, min_periods=n).mean()
    std = s.rolling(n, min_periods=n).std(ddof=0)
    return safe_div((s - mean).to_numpy(), std.to_numpy())


def rolling_pct_rank(x, n: int) -> np.ndarray:
    """当前值在过去 n 根中的分位数（0~1）。"""
    s = _s(x)

    def _rank(a: np.ndarray) -> float:
        return float((a <= a[-1]).mean())

    return s.rolling(n, min_periods=n).apply(_rank, raw=True).to_numpy()


def streak(close) -> np.ndarray:
    """连续上涨/下跌天数（正=连涨，负=连跌，0=平）。"""
    c = _s(close)
    diff = np.sign(c.diff().fillna(0.0).to_numpy())
    out = np.zeros(len(diff))
    for i in range(1, len(diff)):
        if diff[i] > 0:
            out[i] = out[i - 1] + 1 if out[i - 1] > 0 else 1
        elif diff[i] < 0:
            out[i] = out[i - 1] - 1 if out[i - 1] < 0 else -1
        else:
            out[i] = 0
    return out
