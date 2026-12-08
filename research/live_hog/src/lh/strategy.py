"""生猪（LH）多模型日频交易信号。

四个子模型：
1. 趋势：EMA20/60 + ADX14 + 20 日唐奇安突破 + 斜率确认 + 吊灯止损；
2. 波段：25 日突破入场、8 日通道 / ATR / 时间止损，MA60 顺势过滤；
3. 动量：MACD(12,26,9) 金叉/死叉 + EMA50 趋势 + 成交量放大 + ADX 过滤；
4. 震荡：ADX<25 时布林(20,1.5) + RSI14 均值回归。

综合信号按 ADX/ER 识别趋势/震荡行情，对子模型加权投票；
加权得分绝对值达到阈值且至少 N 个子模型同向，才给出 +1/-1 目标仓位。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import indicators as ind


@dataclass
class Params:
    enter_threshold: float = 0.30
    min_agree: int = 2
    adx_trend: float = 23.0
    er_trend: float = 0.30
    er_range: float = 0.22
    # 长周期趋势过滤：多头只在 EMA200 之上、空头只在 EMA200 之下；0 表示关闭
    trend_filter_n: int = 200

    trend: dict = field(
        default_factory=lambda: {
            "ema_fast": 20,
            "ema_slow": 60,
            "adx_min": 20.0,
            "chand_mult": 3.0,
            "slope_n": 20,
            "min_hold": 0,
        }
    )
    swing: dict = field(
        default_factory=lambda: {
            "entry": 25,
            "exit": 8,
            "atr_stop": 2.5,
            "max_hold": 20,
            "trend_ma": 60,
            "adx_min": 15.0,
        }
    )
    momentum: dict = field(
        default_factory=lambda: {
            "macd_fast": 12,
            "macd_slow": 26,
            "macd_signal": 9,
            "ema_trend": 50,
            "adx_min": 18.0,
            "vol_ratio_min": 1.0,
            "oi_lookback": 5,
            "atr_stop": 3.0,
            "max_hold": 15,
        }
    )
    oscillation: dict = field(
        default_factory=lambda: {
            "boll_n": 20,
            "boll_k": 1.5,
            "rsi_n": 14,
            "rsi_low": 40.0,
            "rsi_high": 60.0,
            "adx_max": 25.0,
            "atr_stop": 2.5,
            "max_hold": 5,
        }
    )
    weights_trend: dict = field(
        default_factory=lambda: {
            "trend": 0.35,
            "swing": 0.30,
            "momentum": 0.30,
            "oscillation": 0.05,
        }
    )
    weights_range: dict = field(
        default_factory=lambda: {
            "trend": 0.10,
            "swing": 0.25,
            "momentum": 0.15,
            "oscillation": 0.50,
        }
    )


def _strength(spread_atr: float, adx_val: float, base: float = 0.35) -> float:
    adx_part = float(np.clip((adx_val - 15.0) / 25.0, 0.0, 1.0))
    spread_part = float(np.clip(spread_atr / 3.0, 0.0, 1.0))
    return float(np.clip(base + (1.0 - base) * (0.5 * adx_part + 0.5 * spread_part), 0.05, 1.0))


def trend_model(df: pd.DataFrame, p: dict) -> tuple[np.ndarray, np.ndarray]:
    n = len(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    adx14, _, _ = ind.adx(high, low, close, 14)
    atr14 = ind.atr(high, low, close, 14)
    don_up, don_dn = ind.donchian(high, low, 20)
    long_stop, short_stop = ind.chandelier(high, low, close, 22, p["chand_mult"])
    slope = ind.slope(close, p["slope_n"])
    ema_f = ind.ema(close, p["ema_fast"])
    ema_s = ind.ema(close, p["ema_slow"])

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
    adx14, _, _ = ind.adx(high, low, close, 14)
    atr14 = ind.atr(high, low, close, 14)
    en_up, en_dn = ind.donchian(high, low, p["entry"])
    ex_up, ex_dn = ind.donchian(high, low, p["exit"])
    ma = ind.sma(close, p["trend_ma"])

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

    _, _, hist = ind.macd(close, p["macd_fast"], p["macd_slow"], p["macd_signal"])
    ema_t = ind.ema(close, p["ema_trend"])
    adx14, _, _ = ind.adx(high, low, close, 14)
    atr14 = ind.atr(high, low, close, 14)
    vr = ind.volume_ratio(volume, 20)
    oi = ind.oi_change(hold, p["oi_lookback"]) if np.isfinite(hold).any() else np.zeros(n)
    roc10 = ind.roc(close, 10)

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
    mid, upper, lower = ind.boll(close, p["boll_n"], p["boll_k"])
    rsi_n = ind.rsi(close, p["rsi_n"])
    adx14, _, _ = ind.adx(high, low, close, 14)
    atr14 = ind.atr(high, low, close, 14)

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


def generate_signals(
    df: pd.DataFrame,
    params: Params | dict | None = None,
) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray]]:
    if params is None:
        params = Params()
    if isinstance(params, dict):
        params = Params(**params)

    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)

    t_target, t_score = trend_model(df, params.trend)
    s_target, s_score = swing_model(df, params.swing)
    m_target, m_score = momentum_model(df, params.momentum)
    o_target, o_score = oscillation_model(df, params.oscillation)

    adx14, _, _ = ind.adx(high, low, close, 14)
    er20 = ind.er(close, 20)
    names = ("trend", "swing", "momentum", "oscillation")
    targets = {"trend": t_target, "swing": s_target, "momentum": m_target, "oscillation": o_target}
    scores = {"trend": t_score, "swing": s_score, "momentum": m_score, "oscillation": o_score}

    out = np.zeros(len(df), dtype=float)
    for i in range(len(df)):
        if np.isnan(adx14[i]) or np.isnan(er20[i]):
            continue
        if adx14[i] >= params.adx_trend and er20[i] >= params.er_trend:
            weights = params.weights_trend
        elif adx14[i] < params.adx_trend or er20[i] <= params.er_range:
            weights = params.weights_range
        else:
            weights = {
                k: 0.5 * params.weights_trend[k] + 0.5 * params.weights_range[k]
                for k in names
            }
        total = sum(weights[k] for k in names)
        if total <= 0:
            continue
        s = sum(weights[k] / total * float(scores[k][i]) for k in names)
        if s >= params.enter_threshold:
            direction = 1
        elif s <= -params.enter_threshold:
            direction = -1
        else:
            direction = 0
        if direction != 0:
            agree = sum(1 for k in names if int(targets[k][i]) == direction)
            if agree >= params.min_agree:
                out[i] = float(direction)

    if params.trend_filter_n > 0:
        ema_n = ind.ema(close, params.trend_filter_n)
        for i in range(len(out)):
            if np.isnan(ema_n[i]):
                out[i] = 0.0
            elif out[i] > 0 and close[i] < ema_n[i]:
                out[i] = 0.0
            elif out[i] < 0 and close[i] > ema_n[i]:
                out[i] = 0.0
    return out, targets, scores
