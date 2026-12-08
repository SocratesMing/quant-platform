"""生猪（LH）技术指标库（从平台单文件策略反推恢复）。

所有指标只使用当前 bar 及之前的数据：滚动窗口以当根为右端点，需要前 n 根确认的指标
自然产生 NaN 前缀；策略里用 NaN 判断指标是否就绪，不使用 shift(-1) 或中心化窗口。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def s(x) -> pd.Series:
    return pd.Series(np.asarray(x, dtype="float64"))


def div(a, b, fill: float = 0.0) -> np.ndarray:
    a = np.asarray(a, dtype="float64")
    b = np.asarray(b, dtype="float64")
    out = np.full(len(a), fill, dtype="float64")
    np.divide(a, b, out=out, where=np.abs(b) > 1e-12)
    return out


def sma(x, n: int) -> np.ndarray:
    return s(x).rolling(n, min_periods=n).mean().to_numpy()


def ema(x, n: int) -> np.ndarray:
    return s(x).ewm(span=n, adjust=False, min_periods=1).mean().to_numpy()


def wilder(x, n: int) -> np.ndarray:
    return s(x).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().to_numpy()


def true_range(high, low, close) -> np.ndarray:
    h, l, c = s(high), s(low), s(close)
    prev = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    return tr.to_numpy()


def atr(high, low, close, n: int = 14) -> np.ndarray:
    return wilder(true_range(high, low, close), n)


def adx(high, low, close, n: int = 14) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    h, l, c = s(high), s(low), s(close)
    tr = true_range(h, l, c)
    up = h.diff()
    dn = -l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr_n = wilder(tr, n)
    plus_sm = wilder(plus_dm, n)
    minus_sm = wilder(minus_dm, n)
    pdi = 100.0 * div(plus_sm, atr_n)
    mdi = 100.0 * div(minus_sm, atr_n)
    dx = 100.0 * div(np.abs(pdi - mdi), pdi + mdi)
    return wilder(dx, n), pdi, mdi


def slope(x, n: int) -> np.ndarray:
    """n 日 OLS 斜率 / 均价（归一化）。"""
    series = s(x)
    idx = np.arange(len(series), dtype="float64")
    sx = series.rolling(n, min_periods=n).sum()
    sxx = (series * pd.Series(idx)).rolling(n, min_periods=n).sum()
    start = idx - (n - 1)
    tbar = (n - 1) / 2.0
    var = n * (n * n - 1) / 12.0
    xbar = sx / n
    cov = sxx - pd.Series(start) * sx - n * tbar * xbar
    out = np.where(np.abs(xbar) > 1e-12, (cov / var) / xbar, 0.0)
    out = np.asarray(out, dtype="float64")
    out[np.isnan((cov / var).to_numpy(dtype="float64"))] = np.nan
    return out


def er(close, n: int) -> np.ndarray:
    c = s(close)
    net = (c - c.shift(n)).abs()
    path = c.diff().abs().rolling(n, min_periods=n).sum()
    return div(net.to_numpy(), path.to_numpy())


def rsi(close, n: int = 14) -> np.ndarray:
    c = s(close)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = wilder(gain.to_numpy(), n)
    avg_loss = wilder(loss.to_numpy(), n)
    rs = div(avg_gain, avg_loss, fill=0.0)
    out = 100.0 - 100.0 / (1.0 + rs)
    out[np.isnan(avg_gain)] = np.nan
    return out


def boll(close, n: int = 20, k: float = 2.0):
    c = s(close)
    mid = sma(c, n)
    sd = c.rolling(n, min_periods=n).std(ddof=0).to_numpy()
    return mid, mid + k * sd, mid - k * sd


def donchian(high, low, n: int):
    h, l = s(high), s(low)
    upper = h.shift(1).rolling(n, min_periods=n).max().to_numpy()
    lower = l.shift(1).rolling(n, min_periods=n).min().to_numpy()
    return upper, lower


def chandelier(high, low, close, n: int = 22, mult: float = 3.0):
    h, l = s(high), s(low)
    a = atr(h, l, close, 14)
    long_stop = h.rolling(n, min_periods=n).max().to_numpy() - mult * a
    short_stop = l.rolling(n, min_periods=n).min().to_numpy() + mult * a
    return long_stop, short_stop


def macd(close, fast: int = 12, slow: int = 26, signal: int = 9):
    c = s(close)
    dif = c.ewm(span=fast, adjust=False, min_periods=1).mean() - c.ewm(
        span=slow, adjust=False, min_periods=1
    ).mean()
    dea = dif.ewm(span=signal, adjust=False, min_periods=1).mean()
    hist = (dif - dea).to_numpy()
    return dif.to_numpy(), dea.to_numpy(), hist


def roc(close, n: int = 10) -> np.ndarray:
    c = s(close)
    return (c / c.shift(n) - 1.0).to_numpy()


def volume_ratio(volume, n: int = 20) -> np.ndarray:
    v = s(volume)
    base = v.rolling(n, min_periods=n).mean().to_numpy()
    return div(v.to_numpy(), base, fill=1.0)


def oi_change(hold, n: int = 5) -> np.ndarray:
    h = s(hold)
    return (h / h.shift(n) - 1.0).to_numpy()
