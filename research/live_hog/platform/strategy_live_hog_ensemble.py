"""生猪（LH）多模型综合信号策略（平台版，自动生成）。

来源：research/live_hog。四个子模型：
1. 趋势：EMA20/60 + ADX14 + 20 日唐奇安突破 + 斜率 + 吊灯止损；
2. 波段：25 日突破 / 8 日通道 / ATR / 时间止损 + MA60 过滤；
3. 动量：MACD(12,26,9) + EMA50 + 成交量 + 持仓量 + ADX；
4. 震荡：布林(20,1.5) + RSI14 均值回归。
综合信号按 ADX/ER 分状态加权投票，并用 EMA200 做多空方向过滤。
所有指标只使用当前及历史 bar；平台在下一交易日开盘撮合。
"""

import numpy as np
import pandas as pd

from akquant import FloatParam, IntParam, Strategy


PARAMS = [
    {
        "name": "enter_threshold",
        "label": "综合开仓阈值",
        "type": "float",
        "default": 0.30,
        "min": 0.10,
        "max": 0.80,
        "step": 0.05,
        "description": "加权方向得分的绝对值达到该阈值才给出方向信号",
    },
    {
        "name": "min_agree",
        "label": "最少同向模型数",
        "type": "int",
        "default": 2,
        "min": 1,
        "max": 4,
        "step": 1,
        "description": "至少 N 个子模型与综合方向一致，否则空仓",
    },
    {
        "name": "adx_trend",
        "label": "趋势/震荡分界 ADX",
        "type": "float",
        "default": 23.0,
        "min": 15.0,
        "max": 35.0,
        "step": 1.0,
        "description": "ADX14 ≥ 该值且 ER20 ≥ 0.30 视为趋势行情",
    },
    {
        "name": "trend_filter_n",
        "label": "长周期方向过滤 EMA",
        "type": "int",
        "default": 200,
        "min": 0,
        "max": 250,
        "step": 10,
        "description": "多头只在 EMA 之上、空头只在 EMA 之下；0 表示关闭",
    },
]

DEFAULT_PARAMS = {
    "enter_threshold": 0.30,
    "min_agree": 2,
    "adx_trend": 23.0,
    "trend_filter_n": 200,
    "trend": {"ema_fast": 20, "ema_slow": 60, "adx_min": 20.0, "chand_mult": 3.0, "slope_n": 20, "min_hold": 0},
    "swing": {"entry": 25, "exit": 8, "atr_stop": 2.5, "max_hold": 20, "trend_ma": 60, "adx_min": 15.0},
    "momentum": {"macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "ema_trend": 50,
                 "adx_min": 18.0, "vol_ratio_min": 1.0, "oi_lookback": 5, "atr_stop": 3.0, "max_hold": 15},
    "oscillation": {"boll_n": 20, "boll_k": 1.5, "rsi_n": 14, "rsi_low": 40.0, "rsi_high": 60.0,
                    "adx_max": 25.0, "atr_stop": 2.5, "max_hold": 5},
    "weights_trend": {"trend": 0.35, "swing": 0.30, "momentum": 0.30, "oscillation": 0.05},
    "weights_range": {"trend": 0.10, "swing": 0.25, "momentum": 0.15, "oscillation": 0.50},
}


def _merged(params):
    p = dict(DEFAULT_PARAMS)
    if params:
        for key in ("enter_threshold", "min_agree", "adx_trend", "trend_filter_n"):
            if key in params and params[key] is not None:
                p[key] = params[key]
    return p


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


def slope_ind(x, n: int) -> np.ndarray:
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

def _strength(spread_atr: float, adx_val: float, base: float = 0.35) -> float:
    adx_part = float(np.clip((adx_val - 15.0) / 25.0, 0.0, 1.0))
    spread_part = float(np.clip(spread_atr / 3.0, 0.0, 1.0))
    return float(np.clip(base + (1.0 - base) * (0.5 * adx_part + 0.5 * spread_part), 0.05, 1.0))


def trend_model(df: pd.DataFrame, p: dict) -> tuple[np.ndarray, np.ndarray]:
    n = len(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    adx14, _, _ = adx(high, low, close, 14)
    atr14 = atr(high, low, close, 14)
    don_up, don_dn = donchian(high, low, 20)
    long_stop, short_stop = chandelier(high, low, close, 22, p["chand_mult"])
    slope = slope_ind(close, p["slope_n"])
    ema_f = ema(close, p["ema_fast"])
    ema_s = ema(close, p["ema_slow"])

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos, entry_i = 0, 0
    for i in range(n):
        c = close[i]
        a = atr14[i]
        if (
            np.isnan(adx14[i]) or np.isnan(a) or np.isnan(slope[i])
            or np.isnan(don_up[i]) or np.isnan(don_dn[i]) or np.isnan(long_stop[i])
        ):
            continue
        if pos > 0 and (i - entry_i) >= p["min_hold"]:
            if c < long_stop[i] or c < ema_s[i]:
                pos = 0
                continue
        elif pos < 0 and (i - entry_i) >= p["min_hold"]:
            if c > short_stop[i] or c > ema_s[i]:
                pos = 0
                continue
        long_ok = ema_f[i] > ema_s[i] and adx14[i] >= p["adx_min"] and slope[i] > 0 and c > don_up[i]
        short_ok = ema_s[i] > ema_f[i] and adx14[i] >= p["adx_min"] and slope[i] < 0 and c < don_dn[i]
        if long_ok and pos != 1:
            pos, entry_i = 1, i
            target[i] = 1
            score[i] = _strength(abs(ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
            continue
        if short_ok and pos != -1:
            pos, entry_i = -1, i
            target[i] = -1
            score[i] = -_strength(abs(ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength((ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
        elif pos < 0:
            score[i] = -_strength((ema_s[i] - ema_f[i]) / max(a, 1e-9), adx14[i])
    return target, score


def swing_model(df: pd.DataFrame, p: dict) -> tuple[np.ndarray, np.ndarray]:
    n = len(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    adx14, _, _ = adx(high, low, close, 14)
    atr14 = atr(high, low, close, 14)
    en_up, en_dn = donchian(high, low, p["entry"])
    ex_up, ex_dn = donchian(high, low, p["exit"])
    ma = sma(close, p["trend_ma"])

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos, entry_i, stop_px = 0, 0, 0.0
    for i in range(n):
        c = close[i]
        if (
            i < 1 or np.isnan(adx14[i]) or np.isnan(atr14[i]) or np.isnan(ma[i])
            or np.isnan(en_up[i]) or np.isnan(en_dn[i]) or np.isnan(ex_up[i]) or np.isnan(ex_dn[i])
            or np.isnan(en_up[i - 1]) or np.isnan(en_dn[i - 1])
        ):
            continue
        if pos > 0:
            if c < ex_dn[i] or c < stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        elif pos < 0:
            if c > ex_up[i] or c > stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        long_sig = (
            c > en_up[i] and close[i - 1] <= en_up[i - 1]
            and adx14[i] >= p["adx_min"] and c > ma[i]
        )
        short_sig = (
            c < en_dn[i] and close[i - 1] >= en_dn[i - 1]
            and adx14[i] >= p["adx_min"] and c < ma[i]
        )
        if pos == 0 and long_sig:
            pos, entry_i = 1, i
            stop_px = c - p["atr_stop"] * atr14[i]
            target[i] = 1
            score[i] = _strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
            continue
        if pos == 0 and short_sig:
            pos, entry_i = -1, i
            stop_px = c + p["atr_stop"] * atr14[i]
            target[i] = -1
            score[i] = -_strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
        elif pos < 0:
            score[i] = -_strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
    return target, score


def momentum_model(df: pd.DataFrame, p: dict) -> tuple[np.ndarray, np.ndarray]:
    n = len(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    volume = df["volume"].to_numpy(float)
    hold = df["hold"].to_numpy(float) if "hold" in df else np.full(n, np.nan)

    _, _, hist = macd(close, p["macd_fast"], p["macd_slow"], p["macd_signal"])
    ema_t = ema(close, p["ema_trend"])
    adx14, _, _ = adx(high, low, close, 14)
    atr14 = atr(high, low, close, 14)
    vr = volume_ratio(volume, 20)
    oi = oi_change(hold, p["oi_lookback"]) if np.isfinite(hold).any() else np.zeros(n)
    roc10 = roc(close, 10)

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos, entry_i, stop_px = 0, 0, 0.0
    for i in range(n):
        c = close[i]
        a = atr14[i]
        if i < 2 or np.isnan(hist[i]) or np.isnan(hist[i - 1]) or np.isnan(ema_t[i]) or np.isnan(a):
            continue
        if pos > 0:
            if hist[i] < 0 or c < ema_t[i] or c < stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        elif pos < 0:
            if hist[i] > 0 or c > ema_t[i] or c > stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue

        vol_ok = vr[i] >= p["vol_ratio_min"] if not np.isnan(vr[i]) else True
        adx_ok = adx14[i] >= p["adx_min"] if not np.isnan(adx14[i]) else False
        cross_up = hist[i] > 0 and hist[i - 1] <= 0
        cross_dn = hist[i] < 0 and hist[i - 1] >= 0
        strong_up = hist[i] > 0 and c > ema_t[i] and adx_ok and roc10[i] > 0.02 and oi[i] > 0
        strong_dn = hist[i] < 0 and c < ema_t[i] and adx_ok and roc10[i] < -0.02 and oi[i] > 0

        if pos == 0 and (cross_up or strong_up) and vol_ok and adx_ok:
            pos, entry_i = 1, i
            stop_px = c - p["atr_stop"] * a
            target[i] = 1
            score[i] = _strength(abs(hist[i]) / max(a, 1e-9) * 4.0, adx14[i], base=0.30)
            continue
        if pos == 0 and (cross_dn or strong_dn) and vol_ok and adx_ok:
            pos, entry_i = -1, i
            stop_px = c + p["atr_stop"] * a
            target[i] = -1
            score[i] = -_strength(abs(hist[i]) / max(a, 1e-9) * 4.0, adx14[i], base=0.30)
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength(abs(hist[i]) / max(a, 1e-9) * 4.0, adx14[i], base=0.30)
        elif pos < 0:
            score[i] = -_strength(abs(hist[i]) / max(a, 1e-9) * 4.0, adx14[i], base=0.30)
    return target, score


def oscillation_model(df: pd.DataFrame, p: dict) -> tuple[np.ndarray, np.ndarray]:
    n = len(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    mid, upper, lower = boll(close, p["boll_n"], p["boll_k"])
    rsi_n = rsi(close, p["rsi_n"])
    adx14, _, _ = adx(high, low, close, 14)
    atr14 = atr(high, low, close, 14)

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos, entry_i, stop_px = 0, 0, 0.0

    def _strength_osc(c, mid_v, lower_v, rsi_val):
        band = max(mid_v - lower_v, 1e-9)
        depth = float(np.clip((mid_v - c) / band, 0.0, 1.5))
        rsi_part = float(np.clip((50.0 - rsi_val) / 20.0, 0.0, 1.0))
        return float(np.clip(0.30 + 0.70 * (0.5 * min(depth, 1.0) + 0.5 * rsi_part), 0.05, 1.0))

    for i in range(n):
        c = close[i]
        if (
            np.isnan(mid[i]) or np.isnan(upper[i]) or np.isnan(lower[i])
            or np.isnan(rsi_n[i]) or np.isnan(adx14[i]) or np.isnan(atr14[i])
        ):
            continue
        if pos > 0:
            if c >= mid[i] or c <= stop_px or adx14[i] >= p["adx_max"] or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        elif pos < 0:
            if c <= mid[i] or c >= stop_px or adx14[i] >= p["adx_max"] or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        regime_ok = adx14[i] < p["adx_max"]
        long_sig = regime_ok and low[i] <= lower[i] and c > lower[i] and rsi_n[i] <= p["rsi_low"]
        short_sig = regime_ok and high[i] >= upper[i] and c < upper[i] and rsi_n[i] >= p["rsi_high"]
        if pos == 0 and long_sig:
            pos, entry_i = 1, i
            stop_px = c - p["atr_stop"] * atr14[i]
            target[i] = 1
            score[i] = _strength_osc(c, mid[i], lower[i], rsi_n[i])
            continue
        if pos == 0 and short_sig:
            pos, entry_i = -1, i
            stop_px = c + p["atr_stop"] * atr14[i]
            target[i] = -1
            score[i] = -_strength_osc(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength_osc(c, mid[i], lower[i], rsi_n[i])
        elif pos < 0:
            score[i] = -_strength_osc(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])
    return target, score


def generate_signals(df, params=None):
    p = _merged(params)
    if "hold" not in df.columns and "open_interest" in df.columns:
        df = df.copy()
        df["hold"] = df["open_interest"]
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)

    t_target, t_score = trend_model(df, p["trend"])
    s_target, s_score = swing_model(df, p["swing"])
    m_target, m_score = momentum_model(df, p["momentum"])
    o_target, o_score = oscillation_model(df, p["oscillation"])

    adx14, _, _ = adx(high, low, close, 14)
    er20 = er(close, 20)
    names = ("trend", "swing", "momentum", "oscillation")
    targets = {"trend": t_target, "swing": s_target, "momentum": m_target, "oscillation": o_target}
    scores = {"trend": t_score, "swing": s_score, "momentum": m_score, "oscillation": o_score}
    threshold = float(p["enter_threshold"])
    min_agree = int(p["min_agree"])
    adx_trend = float(p["adx_trend"])
    w_trend = p["weights_trend"]
    w_range = p["weights_range"]

    out = np.zeros(len(df), dtype=float)
    for i in range(len(df)):
        if np.isnan(adx14[i]) or np.isnan(er20[i]):
            continue
        if adx14[i] >= adx_trend and er20[i] >= 0.30:
            weights = w_trend
        elif adx14[i] < adx_trend or er20[i] <= 0.22:
            weights = w_range
        else:
            weights = {k: 0.5 * w_trend[k] + 0.5 * w_range[k] for k in names}
        total = sum(weights[k] for k in names)
        if total <= 0:
            continue
        s = sum(weights[k] / total * float(scores[k][i]) for k in names)
        if s >= threshold:
            direction = 1
        elif s <= -threshold:
            direction = -1
        else:
            direction = 0
        if direction != 0:
            agree = sum(1 for k in names if int(targets[k][i]) == direction)
            if agree >= min_agree:
                out[i] = float(direction)

    trend_n = int(p["trend_filter_n"])
    if trend_n > 0:
        ema_n = ema(close, trend_n)
        for i in range(len(out)):
            if np.isnan(ema_n[i]):
                out[i] = 0.0
            elif out[i] > 0 and close[i] < ema_n[i]:
                out[i] = 0.0
            elif out[i] < 0 and close[i] > ema_n[i]:
                out[i] = 0.0
    return out


class AkQuantStrategy(Strategy):
    """平台事件驱动包装：每根 bar 取最近 340 根历史求值。"""

    enter_threshold = FloatParam(
        0.30, title="综合开仓阈值", description="加权方向得分绝对值阈值", ge=0.10, le=0.80
    )
    min_agree = IntParam(
        2, title="最少同向模型数", description="至少 N 个子模型同向", ge=1, le=4
    )
    adx_trend = FloatParam(
        23.0, title="趋势/震荡分界 ADX", description="ADX14 ≥ 该值且 ER20 ≥ 0.30 为趋势", ge=15.0, le=35.0
    )
    trend_filter_n = IntParam(
        200, title="长周期方向过滤 EMA", description="多头需在 EMA 上、空头需在 EMA 下；0 关闭", ge=0, le=250
    )

    history_window = 340
    warmup_period = 1

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._last_target = {}

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume", "open_interest"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        if "hold" not in frame.columns:
            frame["hold"] = frame["open_interest"] if "open_interest" in frame.columns else np.nan
        return frame

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        # 不显式传 symbol：由执行后端用当前 bar 解析，避免单标的回测里
        # bar.symbol 与持仓键不一致导致重复下单 / 仓位累积。
        position = float(self.get_position())
        previous = int(getattr(self, "_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position()
        if target != 0:
            # 与研究端固定 1 手口径一致；平台仿真的实际手数由账户 position_pct 决定
            self.order_target(target=float(target))
        self._last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
